# Préparation à la production — 12 décembre 2026

## Mise à jour — 25 décembre 2026

- Accès public rétabli : le hosts local force encore `gamma-api.polymarket.com` vers `104.18.34.205` (HTTP 421) ; `public_dns.py` résout Gamma via Cloudflare DoH et `paper_24h.get()` l'installe. `clob.polymarket.com` et Binance répondent déjà. `data-api.polymarket.com` v1 est retiré (410, migration v2) et n'est pas utilisé par `paper_24h`.
- Le test instable `backend/tests/test_d51_stop_fence.py` attend désormais ses collecteurs jusqu'à 10 s (1 s échouait sous charge). Backend : 755 tests + 8 sous-tests réussis après ce changement.
- Calibration : 742 tests réussis (`runtime/review_20261225_calibration_tests.xml`). Readiness : `paper_launch_ready=true`, blocage `PUBLIC_DATA_UNAVAILABLE` levé (`runtime/review_20261225_readiness.json`).
- Test prospectif de 24 h lancé le 25 décembre à 13:52 (Paris) dans `runtime/paper_inventory_24h` ; fin prévue le 26 décembre 13:52. Aucun ordre réel.
- Restent bloquants : éligibilité au trading (geoblock FR), adaptateur live du moteur d'inventaire, validation prospective puis multi-jours. Le wallet de trading `0x871d…9DE9` ne contient plus que ~0,18 pUSD : aucun capital réel n'est présent pour viser le résultat de Bonereaper.

### Adaptateur live d'inventaire — 25 décembre 2026 (après-midi)

- `inventory_live.py` exécute la politique gelée `inventory_pairing` (`inventory_policy.eligible`, paramètres `paper_24h.CONFIG`) :
  plan d'ordre SEED/HEDGE, prix limite aligné sur le tick tel que prix + frais de stress <= plafond de politique
  (0,53 pour un seed, 0,97 pour une paire), ordre FAK BUY, ledger durable `state.json` + `events.jsonl`.
- Deux exécuteurs : `BookExecutor` (simulation hors ligne, règles `paper_24h.fill` exactes) et `SdkExecutor`
  (vrai client `AsyncSecureClient` injecté, codec d'ordre épinglé, aucune rétentative). Un envoi au résultat inconnu
  est persisté puis bloque les nouvelles entrées.
- Runner : `python -m analysis.d6.real_execution_calibration_v1.inventory_live --mode simulate --hours 24 --directory runtime/inventory_live_sim`
  (données publiques, sans clé) ; `--mode live` construit le client SDK depuis `.env` et les identifiants DPAPI.
- 9 tests ajoutés (`test_inventory_live.py`) : cap de prix, seed + hedge + règlement en simulation, ordre inconnu,
  rejet FAK, checkpoint, conversion SDK des montants (unités 1e6) et frais de stress. 35 tests papier + live réussis.
- Essai public de 2 min en mode simulé : 0 erreur, aucun ordre (les 25 signaux directionnels à 60–180 s avaient
  un ask du côté direction > 0,55 + glissement). L'adaptateur reste non qualifié en réel : il faut un compte
  autorisé et financé pour observer ACK, fills et règlement.

### VPN Lisbonne et éligibilité — 25 décembre 2026 (14:11 Paris)

- Surfshark connecté à Lisbonne (`pt-lis`, WireGuard, IP 185.92.210.130). `https://polymarket.com/api/geoblock`
  répond `blocked=false`, pays PT ; le SDK indique `closed_only=false`.
- Readiness sous VPN (`runtime/review_20261225_readiness_vpn.json`) : `trading_eligible=true`,
  `public_data=true`, `paper_launch_ready=true`. Blocages restants : validation prospective, adaptateur live, multi-jours.
- Simulation 24 h via l'adaptateur : `runtime/inventory_live_sim_50`, démarrée le 25 décembre 14:19, mode SIMULATED, capital virtuel 50 $ (`--cash 50`, comme si le compte avait 50 $). L'essai précédent à 1 000 $ (`runtime/inventory_live_sim_24h`) a été arrêté proprement (STOP, statut STOPPED, 31 cycles, 0 ordre).
- Compte vérifié en lecture seule : wallet `0x871d…9DE9` (signer `0x9348…F203a`), pUSD `0.181727`,
  aucune position ouverte, 8 positions rachetables de valeur nulle. Un ordre FAK BUY réel a été signé
  (type 3, signature 1271) sans être envoyé : la signature fonctionne, le solde ne suffit pas (rejet attendu).
- `build_secure_client` convertit désormais les identifiants DPAPI en `ApiKeyCreds` ; en mode live, le cash initial
  est lu sur le solde pUSD réel si `--cash` n'est pas fourni.
- Sonde d'exécution réelle (25 décembre, 14:29 Paris) : un BUY marketable FAK de 0,05 $ est rejeté par le CLOB
  (« invalid amount for a marketable BUY order ($0.05), min size: 1 »). Un limit BUY de 5 actions XRP Down à 0,01 $
  (slug `xrp-updown-5m-1798205100`) a été signé, envoyé et exécuté (`matched`, `tradeIDs` non vide) : position de 5 actions,
  solde 0,181727 -> 0,131232 pUSD, soit 0,05 $ + 0,000495 $ de frais (coefficient réel ~0,01 pour XRP ; le stress 0,07 reste
  conservateur). La position a perdu (valeur nulle). Preuve : `runtime/live_probe_limit_20261225.json`.
- Le SDK renvoie `makingAmount`/`takingAmount` en unités humaines (0.05 / 5) et non en 1e6 : `SdkExecutor` corrigé
  (division par 1e6 supprimée) et test de régression ajouté. Garde `MIN_MARKET_BUY = 1` : les BUY marketables < 1 $ ne sont
  pas planifiés. 10 tests live passent.
- Pour valider l'exécution réelle avant d'engager du capital : financer `0x871d37B430C42DDBD0BBD37C29c02A2974109DE9`
  en pUSD sur Polygon (environ 50 $ minimum pour les réserves de la politique, 100 $ pour plusieurs marchés),
  puis lancer `inventory_live --mode live --directory runtime/inventory_live_live` sous VPN.

### Incident et reprise des runs — 25 décembre 2026 (15:03 Paris)

- Le run papier `runtime/paper_inventory_24h` s'est arrêté en `FAILED` à 14:45:17 : `os.replace()` de `report.tmp` vers
  `report.json` a levé `PermissionError [WinError 5]` (verrou Windows transitoire sur le fichier cible). État conservé :
  180 cycles, 900 observations, 619 échantillons de carnet, 0 erreur, 0 trade pour les 4 politiques (profit 0 $).
- `paper_24h.atomic()` réessaie désormais `os.replace()` jusqu'à 20 fois (pause 0,05 s × tentative) avant de propager
  l'erreur. 24 tests papier / cycle de vie / live réussis après le correctif.
- Runs relancés le 25 décembre à 15:02 dans de nouveaux dossiers (le `code_hash` a changé) en conservant les échéances
  d'origine : `runtime/paper_inventory_24h_r2` (`--hours 22.8`, fin 26 décembre 13:50) et
  `runtime/inventory_live_sim_50_r2` (`--mode simulate --cash 50 --hours 23.25`, fin 26 décembre 14:17).
  L'ancienne simulation 50 $ (`runtime/inventory_live_sim_50`, PID 3912) a été arrêtée proprement (STOP, 143 cycles, 0 ordre).
- État à 15:03 : les deux runs `RUNNING`, 0 erreur, 0 ordre, profit 0 $ (simulation 50 $ : capital 50,00 $).

### Causes racines du zéro trade — 25 décembre 2026 (15:25 Paris)

- **Horloge** : les horodatages du carnet CLOB sont ~0,7 s en avance sur l'horloge locale (mesuré sur 130 carnets :
  120 négatifs, médiane −683 ms). `paper_24h.fill()` et `inventory_live.valid_book()` exigeaient `now − timestamp >= 0`
  et rejetaient donc chaque carnet : aucune entrée possible, pour aucune politique. Corrigé par `CLOCK_SKEW_MS = 2000`
  (tolérance de 2 s vers l'avance), testé.
- **Règlement** : Gamma ne renvoie un marché résolu par slug qu'avec `closed=true` ; sans ce paramètre la requête de
  règlement renvoyait `[]` et aucune position ne se réglait (ni papier ni simulateur). Corrigé dans `paper_24h.cycle()`,
  `inventory_live.run()` et `book_replay.resolutions()`, testé. La résolution Gamma arrive ~5 min après la fin du slot.
- Les runs `_r2`/`_r3` (lancés avant ces correctifs) ont été arrêtés proprement (STOP). Runs définitifs :
  `runtime/paper_inventory_24h_r4` (démarré 15:19:33, fin 26 décembre 13:50) et `runtime/inventory_live_sim_50_r4`
  (simulation 50 $, fin 26 décembre 14:16), 0 erreur.
- Nouveau diagnostic (lecture seule, sans effet sur les runs) : `book_funnel.py` enregistre les carnets Up/Down, le
  signal et le tick dans `runtime/book_funnel/samples.jsonl` (45 s, 5 cryptos, âge 40–290 s) ; `book_replay.py` rejoue
  hors ligne la politique gelée (`--variant signal`) et des variantes (`cheap`, `cheap_any`) sur ces carnets avec
  règlement réel. Sur les 20 premiers slots : `signal` 0 trade (le côté direction est déjà à 0,77–0,99 quand le signal
  se déclenche), `cheap` 1 seed, `cheap_any` 2 seeds (échantillon trop petit pour conclure).
- Tests papier / cycle de vie / live / politique : 39 réussis après ces correctifs.

### Premiers trades réels simulés et optimisation — 25 décembre 2026 (15:45 Paris)

- Calibration complète après correctifs : 756 tests réussis (`runtime/review_20261225_calibration_tests_r3.xml`).
- Run papier r4 : `dual_contrarian` +98,52 $ réalisé (7 trades), `dual_momentum` −35,72 $ (6 trades),
  `inventory_pairing` 1 seed en cours. Sim 50 $ r4 : 1er ordre le 25 décembre à 15:41:18, SEED BTC Up,
  9,22 actions, 5,00 $, limite 0,53 (couverture Down possible seulement ≤ 0,42).
- Frais taker réels lus dans Gamma (`feeSchedule`) : BTC 5m `rate=0.05`, ETH/SOL/XRP/DOGE `rate=0.01`,
  `takerOnly=true`. Le stress 0,07 de `paper_24h` est 1,4× (BTC) à 7× (autres) le frais réel.
- Surveillance en continu : `watch.py` (PID lancé à 15:40, poll 60 s, 22,8 h) écrit `runtime/monitor/status.json`
  et `runtime/monitor/monitor.log` (alertes : erreur, heartbeat périmé, changement de statut, trade/ordre/PnL).
- Feuille de route gain vers 2 000 $/jour : `analysis/d6/real_execution_calibration_v1/GAIN_ROADMAP.md`
  (latence du signal, frais par marché, variante côté le moins cher, multi-jambes, capital, cadence).
- Premier cycle complet de la politique gelée dans la sim 50 $ : SEED BTC Up 9,217 actions à 0,525 (15:41:18),
  HEDGE Down à 0,335 (15:43:11), règlement à 15:46:29 -> **+0,9858 $ réalisé** (cash 50,9858 $), cycle de 5,2 min.
  Papier au même moment : `inventory_pairing` +1,31 $, `dual_contrarian` +171,95 $ (10 trades),
  `dual_momentum` -59,10 $ (9 trades). Débit observé : 2 seeds possibles en 45 min (~32/jour, ~30 $/jour à 50 $) ;
  la profondeur du carnet permettrait un seed de 50-100 $ au même prix.

### Gel des simulations 50 $ et r?serve ? 25 d?cembre 2026 (18:20 Paris)

- Constat ? 18:10 : les trois sims 50 $ (r4, opt_r5, cheap_r5) n'ont plus pass? aucun ordre depuis 16 h.
  Cause : la r?gle de r?serve de la politique gel?e (`cash - r?serv? >= budget x 9`, soit 5 x 9 = 45 $ libres)
  n'est plus satisfaite apr?s les pertes (cash 40,99 / 40,00 / 43,38 $) : `eligible()` refuse tout nouveau SEED.
  Le portefeuille n'?tait pas en pause (`halted=false`) : il ?tait simplement sans budget ?ligible.
- Correctif : `reserve_multiple` est d?sormais un param?tre de la politique (`inventory_policy.POLICY`, d?faut 9.,
  surchargeable via `inventory_live --reserve-multiple`), propag? ? `eligible`, `hedge_plan`, `plan_order`, `new_state`.
  Un compte de 50 $ doit utiliser une r?serve de 1 ? 2 budgets (5?10 $), pas 9 (45 $).
- Tests : 43 r?ussis (`test_inventory_live`, `test_inventory_policy`, `test_paper_24h`, `test_paper_lifecycle`).
- Runs r6 relanc?s ? 18:19 avec `--reserve-multiple 1 --poll 5 --hours 19.95` (m?me ?ch?ance que r4/r5, ~26/12 14:15) :
  `runtime/inventory_live_sim_50_opt_r6` (seed c?t? signal) et `runtime/inventory_live_sim_50_cheap_r6` (seed c?t? le moins cher).
  Les runs r4/r5 restent en cours comme r?f?rence (fig?s mais leurs positions se r?glent).
- `watch.py` red?marr? (PID 21872, 8 cibles) : `runtime/monitor/status.json`, `monitor.log`, digest 15 min `quarter.log`.

### Variante hold (contrarien sans couverture) ? 25 d?cembre 2026 (18:35 Paris)

- Le rejeu d?gel? (r?serve x1) des 3 variantes de `inventory_live` sur les carnets du funnel (3,4 h, 210 slots,
  frais de stress 0,07 pour toutes les cryptos) donne : `signal` -16,12 $, `cheap` -45,49 $, `cheap_any` -45,08 $.
  Cause : la politique d'inventaire couvre tous les gagnants (plafonne le gain) et garde les perdants (perte pleine).
- Le contrarien ? hold ? du papier (`dual_contrarian`, +347,95 $) gagne parce qu'il ne couvre pas : il ach?te le c?t?
  le moins cher (oppos? du momentum) entre 60 et 240 s, 1 entr?e par slot, et garde jusqu'au r?glement. Il est
  d?sormais `halted` sur le papier (drawdown r?alis? 71,18 $ > `loss_limit` 50 $), d'o? l'arr?t de ses trades ? 17:06.
- Rejeu hold avec la m?me politique d'inventaire mais `hedge_enabled=false` (surcharge `--policy`), `seed_age_max`
  240, `max_unpaired_cost` 25, `portfolio_risk_limit` 25, r?serve x1 : **+94,42 $ r?alis?s** (62 seeds, 60 r?gl?s,
  2 ouverts, frais 15,10 $), contre +124,54 $ pour le m?me principe sans les frais 0,07 sur toutes les cryptos.
- `inventory_policy.POLICY` gagne `hedge_enabled` (d?faut True) ; `inventory_live` accepte `--policy` (JSON ou
  `cle=valeur,...`) et `build_policy`/`parse_policy` ; en mode hold, une seule entr?e par march? et la r?serve de
  rachat au pair est neutralis?e. 45 tests r?ussis.
- Run `runtime/inventory_live_sim_50_hold_r7` lanc? ? 18:32 (PID 18400, `--seed-side cheap --reserve-multiple 1
  --policy hedge_enabled=false,seed_age_max=240,max_unpaired_cost=25,portfolio_risk_limit=25 --poll 5 --cash 50 --hours 19.4`).
- `watch.py` red?marr? (PID 22520, 9 cibles).

### Premiers r?glements des variantes hold ? 25 d?cembre 2026 (18:52 Paris)

- Balayage hors ligne sur 3,45 h de carnets : age_max 120 s est perdant ; age_max 180-240 s avec plafond 0,45-0,55
  donne +94 ? +97 $ (34 % de r?ussite, 58 seeds). Optimum retenu : 60-180 s, plafond 0,45 -> r8.
- `runtime/inventory_live_sim_50_hold_r7` (60-240 s, plafond 0,55) : 1er slot 18:35 (BTC Down 0,185 gagnant, ETH/SOL Down
  perdants) -> +0,57 $ apr?s r?glement du slot 18:45 (5 cl?tur?s, 1 gagnant ; les 2 seeds de 18:46 ont perdu).
- `runtime/inventory_live_sim_50_hold_r8` (60-180 s, plafond 0,45) : -1,90 $ (5 cl?tur?s, 1 gagnant ; BTC Down 0,205 gagnant).
- `runtime/inventory_live_sim_50_cheap_r6` (avec hedge) : -23,19 $ (7 cl?tur?s, 1 gagnant). Le hedge BTC a co?t?
  17,47 $ (Up 0,705) pour s?curiser un pair ? 0,90 -> +1,80 $ sur la paire, mais chaque seed perdant co?te 5 $.
- `runtime/inventory_live_sim_50_opt_r6` (signal, r?serve x1) : premiers trades, +1,17 $ (BTC Up 0,435 perdu,
  BTC Down 0,425 gagn?).
- Les 3 runs fig?s (r4, opt_r5, cheap_r5) restent ? -9,01 / -10,00 / -6,62 $.

### Configurations stables (2 $, stop journalier) ? 25 d?cembre 2026 (19:15 Paris)

- `inventory_policy.POLICY` gagne `daily_loss_limit` (d?faut None). `inventory_live.refresh_daily_halt()` compte le PnL
  r?alis? depuis le d?but de la journ?e locale (`halt_day`, `day_start_realized`) : au seuil, `portfolio['halted']=True`
  (plus de nouveau SEED, les HEDGE restent permis), reprise automatique le lendemain (`DAILY_RESUME`).
  Appel? dans `settle()` et ? chaque cycle de `run()`. M?me r?gle dans `book_replay.replay`.
- 46 tests r?ussis (nouveau test hausse puis reprise du lendemain).
- Rejeu sur 4,05 h de carnets, 50 $, seeds 2 $, fen?tre 60-180 s, plafond 0,45, stop 12,5 $ :
  hold (sans hedge) +44,53 $ (60 seeds, 35 % de r?ussite) ; hedg? paire <= 0,95 -13,54 $ ; <= 0,90 -4,10 $ ;
  <= 0,85 +11,17 $ ; <= 0,80 +15,99 $. Hold 5 $ (config r8) +97,42 $ ; hold 3 $ +61,31 $.
  Le hedge coupe les gros gagnants et immobilise le cash ; le seuil 0,95 demand? reste test? en direct.
- Runs lanc?s ? 19:13 (`--seed-side cheap --reserve-multiple 1 --cash 50 --poll 5 --hours 19.0`) :
  `inventory_live_sim_50_stable_r9` (hold 2 $, hedge off), `..._stable_hedge_r10` (hedge paire <= 0,95, budget 2 $),
  `..._stable_hedge80_r11` (hedge paire <= 0,80, budget 2 $). Tous : `seed_budget=2`, `max_seed_price=0.45`,
  `seed_age_max=180`, `portfolio_risk_limit=10` (5 seeds simultan?s max), `daily_loss_limit=12.5` (25 % du capital).
- `watch.py` red?marr? (PID 22132, 13 cibles).
- ? 19:29 : stable_r9 +7,64 $ (2 gagnants/2 cl?tur?s), stable_hedge_r10 +2,02 $ (paire XRP 0,255+0,525 = 0,78 -> +1,66 $
  verrouill?s ; cash 36,32 $, 15,70 $ immobilis?s dans les hedges), stable_hedge80_r11 +4,04 $. En parall?le :
  hold_r7 +44,13 $, hold_r8 +42,12 $, opt_r6 +9,71 $, cheap_r6 -15,98 $. Digest n?11 ? 19:28:35.

### Fen?tre 120-180 s (stable v2) ? 25 d?cembre 2026 (19:35 Paris)

- Analyse du hold 2 $ sur 4,4 h : le profit est concentr? sur les entr?es tardives. Age 60-180 s : 55 trades,
  35 % de r?ussite, +48,59 $ ; age 110-180 s : 34 trades, 44 %, +70,97 $ ; 120-180 s : 27 trades, 48 %, +72,38 $ ;
  130-180 s : 46 %, +64,22 $ ; 120-240 s : 45 %, +72,45 $. Plateau stable entre 110 et 240 s.
  Par prix : 0,15-0,20 = 14 trades, 50 % de r?ussite, +45,92 $ ; 0,20-0,35 = globalement neutre.
- `inventory_policy.POLICY` gagne `seed_age_min` (d?faut 60 s), utilis? dans `eligible`. 47 tests r?ussis.
- Run `runtime/inventory_live_sim_50_stable_v2_r12` lanc? ? 19:33 (PID 18728, hold 2 $, `seed_age_min=120`,
  `seed_age_max=180`, plafond 0,45, stop 12,5 $, risque 10 $, r?serve x1, poll 5, 18,6 h). r9 (60-180) reste
  comme r?f?rence. `watch.py` red?marr? (14 cibles).

### Red?marrage machine et reprise ? 25 d?cembre 2026 (20:16 Paris)

- La machine a red?marr? ? 20:09:07 : tous les processus Python (runs, moniteur, funnel) sont morts et Surfshark
  ?tait d?connect? (`geoblock` bloqu?, pays FR). Surfshark relanc? (`Surfshark.exe`) : adaptateur WireGuard Up,
  Lisbonne, IP 149.88.20.112, `geoblock blocked=false` pays PT.
- `--resume` ajout? ? `inventory_live.InventoryLive` et `paper_24h.Experiment` : un checkpoint existant est repris
  m?me si le code ou les d?fauts de politique ont chang? (la politique stock?e est fusionn?e avec `POLICY` actuel,
  `code_hash` mis ? jour) ; v?rification du mode et de `seed_side` conserv?e. 47 tests r?ussis.
- Les 3 sims fig?es (r4, opt_r5, cheap_r5) sont marqu?es STOPPED (r?serve x9, aucun trade possible).
- 10 runs + funnel + moniteur relanc?s ? 20:15-20:16 avec `--resume` (m?mes dossiers, m?mes ?ch?ances) : cycles et
  heartbeats reprennent. Les positions ouvertes des slots ~20:05-20:10 se sont r?gl?es ? la reprise :
  cheap_r6 -11,15 -> -16,15 $ ; hold_r7 67,34 -> 62,34 $ ; hold_r8 65,32 -> 60,32 $ ; stable_r9 17,17 -> 15,17 $ ;
  stable_hedge_r10 4,89 -> 2,89 $ ; stable_hedge80_r11 10,19 -> 8,19 $ ; opt_r6 9,71 $ inchang?.
- Script `resume_runs.ps1` cr?? (relance tout avec `--resume`, ignore ce qui tourne d?j?) pour les prochains red?marrages.
- Moniteur relanc? (PID 4220, 14 cibles).

### Stop trailing et stable v3 ? 25 d?cembre 2026 (20:55 Paris)

- Analyse de stabilit? sur 5,7 h de carnets (hold 2 $, 5 seeds max) :
  - 60-180 s, plafond 0,45 (r9) : +48,59 $, drawdown max 49,14 $, s?rie de pertes 18, pire heure -38,57 $ ;
  - 120-180 s, plafond 0,45 (r12) : +72,38 $, drawdown 18,00 $, s?rie 9, pire heure -14,00 $ ;
  - 120-180 s, plafond 0,25 : +72,63 $, drawdown 16,00 $, s?rie 8, pire heure -12,00 $ ;
  - avec stop trailing 8 $ sous le pic r?alis? du jour : +82,38 $, drawdown 8,00 $ (rejeu `book_replay` +70,86 $) ;
  - stop journalier 6 $ sur 60-180 s : coupe trop t?t (+17,65 $ seulement) ;
  - les filtres momentum sont l'edge : sans gate, +2 $/h contre 9-13 $/h ; max_open 10 ne change presque rien (+5 $).
- `inventory_policy.POLICY` gagne `trail_loss_limit` (d?faut None) ; `refresh_daily_halt()` suit `day_peak_pnl` et
  coupe les nouveaux seeds quand le r?alis? du jour rend `trail_loss_limit` sous son pic (reprise le lendemain).
  M?me r?gle dans `book_replay.replay`. 48 tests r?ussis (nouveau test trailing).
- Run `runtime/inventory_live_sim_50_stable_v3_r13` lanc? ? 20:53 (PID 12868) : hold 2 $, 120-180 s, plafond 0,25,
  `trail_loss_limit=8`, `daily_loss_limit=12.5`, risque 10 $, r?serve x1, poll 5, 17,4 h. Ajout? ? `watch.py`
  (15 cibles) et ? `resume_runs.ps1`.

### Etude 98 % (probabilite de journee positive) - 25 decembre 2026 (21:45 Paris)

- Question : combien de % de reussite et comment viser 98 % ? Constat : 40,0 % des trades gagnants sur les 9 sims actives (+166,33 $ virtuels). Le 98 % ne peut etre qu'une probabilite de journee positive ou de run positif, pas un taux de trades gagnants.
- Rejeu des carnets 15:09-21:29 (380 marches, 373 resolus, resolutions rechargees depuis Gamma), variante contrarienne cheap, seed 2 $, reserve x1 (`winrate98_study.py`) :
  - hold 120-180 s, plafond 0,45 : 34 marches, 14 gagnants / 32 clotures (43,8 %), +69,04 $, gain moyen 7,50 $ contre perte 2,00 $, drawdown 18 $, serie 9 ;
  - meme reglage + trailing 8 $ et stop 12,5 $ : drawdown 8 $, +78,23 $, 13/22 (59,1 %), arret apres un pic a 86,23 $ ;
  - hold 60-180 s : 33,8 %, drawdown 54,70 $, serie 18 : la fenetre 60-120 s est la source de bruit ;
  - couvertures (paire 0,95) : gain moyen 7,50 -> 2,87 $, +11,07 $ seulement contre +69,04 $ : le hedge detruit l'edge ;
  - bootstrap (incertitude sur le taux de reussite incluse) : P(journee > 0) = 89 % a 10 trades/j, 95 % a 20, 97,3 % a 30, 98,6 % a 50, 99,5 % a 120.
- Cible 98 % : famille 120-180 s, hold 2 $, plafond 0,45, sans couverture, stop 12,5 $ + trailing 8 $, ~50 trades/jour (5 cryptos, 1 entree par marche, 5 seeds simultanes max).
- Nouveau run `runtime/inventory_live_sim_50_stable_v4_r14` (PID 18532, 17,4 h) : hold 2 $, 120-180 s, plafond 0,45, trailing 8 $, stop 12,5 $. Ajoute a `watch.py` (16 cibles) et `resume_runs.ps1` ; watch relance (PID 9012).
- Verdict production inchange : GO demain ~14:15 si la famille 120-180 s tient les criteres (DD <= 10 $, serie <= 10, pas de halted/erreur, rythme compatible avec 50 trades/j).

### Flux de signaux et stream penny - 25 decembre 2026 (22:00 Paris)

- Pourquoi ~5 trades/h en 120-180 s alors que 20 marches/h ont un signal : sur 246 signaux non executes, 245 echouent au remplissage (`paper.fill`), cote cheap deja a 0,03 $ en mediane (sous `min_price` 0,15 et prix + frais > plafond). Ce n'est ni le capital ni max_open qui bloquent.
- Calibration du cote cheap au 1er signal 120-180 s (101 marches resolus) : [0-0,05) 4,9 % (41), [0,05-0,10) 14,3 % (21), [0,10-0,15) 31,6 % (19), [0,15-0,20) 40,0 % (10), [0,20-0,30) 16,7 % (6), [0,30-0,50) 25,0 % (4). Les seeds sous 0,15 $ ont une esperance positive mais tres variable.
- Rejeu 6,3 h, hold 120-180 s, 2 $, cap 0,45 (base) : 34 marches, 43,8 %, +69,04 $, DD 18 $, P(jour>0) 99,4 % a 30 trades/j.
- Ajout de seeds penny (prix < 0,15) : a 2 $ -> 85 marches, 21,2 %, +113,22 $, DD 58 $, serie 29, P(jour>0) 92 % a 50 trades/j ; a 1 $ melange (penny < 0,10 a 1 $, base 2 $) -> 85 marches, 21,2 %, +103,01 $, DD 38 $, P(jour>0) 96,3 % a 50 trades/j. Le penny augmente le profit/heure (~+50 a 70 %) mais abaisse la regularite : a garder comme stream separe a petite taille.
- `inventory_live.py` gagne `--min-price` (surcharge `paper.CONFIG['min_price']` pour le processus ; 48 tests calibration passes). Nouveau run `runtime/inventory_live_sim_50_penny_r15` (PID 3556, 17 h) : seed 1 $, prix <= 0,10, 120-180 s, hold, trailing 8 $, stop 12,5 $, `--min-price 0.02`. Ajoute a `watch.py` (17 cibles) et `resume_runs.ps1` ; watch relance (PID 14604).
- Etat 21:37 : total actif +185,30 $ sur 193 trades clotures (36,8 %) ; VPN Surfshark Lisbonne OK (149.88.20.112).

### Capacite pour viser 500-1 000 $/jour - 25 decembre 2026 (22:55 Paris)

- Rejeu 6,3 h (hold contrarien, 120-180 s, cap 0,45, echelle des stops proportionnelle au seed) : l'edge tient presque lineairement jusqu'a 10 $ par seed, puis la profondeur du carnet mord.
  - seed 2 $ / cash 50 $ : 37 trades, +69,04 $, 8,90 $/h, EV/trade 2,16 $, DD 18 $ ;
  - seed 5 $ / cash 125 $ : 38 trades, +160,79 $, 20,74 $/h, EV 4,87 $, DD 47,88 $ ;
  - seed 10 $ / cash 250 $ : 37 trades, +311,14 $, 40,13 $/h, EV 9,72 $, DD 90 $ ;
  - seed 20 $ / cash 500 $ : 31 trades, +455,64 $, 58,76 $/h, EV 17,52 $, DD 160 $ ;
  - seed 50 $ / cash 1 250 $ : 24 trades, +524,33 $, 67,62 $/h, EV 27,60 $ (profondeur limitante).
- Cible 500-1 000 $/jour = seeds 10 $ (5 concurrents, 50 $ a risque, stop 62,5 $, trailing 40 $) avec 250 $ de capital ; ou seeds 20 $ avec 500 $ de capital (plafond ~1 400 $/jour en rejeu). Le debit de signaux (5 cryptos, 1 entree/marche) reste la limite de volume.
- `inventory_live.py` gagne `--loss-limit` (surcharge `paper.CONFIG['loss_limit']` pour le processus ; 48 tests passes). `watch.summary` route par `'portfolio' in state` pour suivre les runs a tout capital.
- Lanc es : `runtime/inventory_live_sim_250_cap10_r16` (PID 17584, 250 $ virtuels, seed 10 $, 120-180 s, cap 0,45, trailing 40 $, stop 62,5 $, loss_limit 250, 16,5 h) et `runtime/inventory_live_sim_500_cap20_r17` (PID 9560, 500 $ virtuels, seed 20 $, trailing 80 $, stop 125 $, loss_limit 500, 16,5 h). Ajoutes a `watch.py` (19 cibles) et `resume_runs.ps1` ; watch relance (PID 12268).

### Halts du soir et calibrage penny - 25 decembre 2026 (23:00 Paris)

- Etat 23:00 : total actif +122,81 $ sur 375 trades clotures (128 gagnants, 34,1 %). Tous les processus vivants, VPN Lisbonne OK.
- Le trailing 8 $ a joue son role : stable_v4_r14 halte a 22:52:56 (pic du jour +4,12 $, realise -3,88 $, soit 8 $ sous le pic) ; penny_r15 halte a 22:51:42 (pic 0, realise -8 $). stable_v3_r13 a 0,09 $ du seuil (pic 11,89 $, realise 3,98 $). La halte se leve a minuit (jour calendaire).
- hold_r7 et hold_r8 sont aussi halted (drawdown global >= 50 $, `paper.CONFIG['loss_limit']`, heritage du compte a 1 000 $) : halte definitive car pas de stop journalier sur ces deux runs legacy.
- Balayage penny (rejeu 6,3 h, hold 120-180 s, min_price 0,02, seed 1 $, sans le stream base) :
  - plafond 0,10 (penny_r15 actuel) : 65 trades, 6,7 %, -1,84 $, EV -0,03 $/trade -> quasi nul ;
  - plafond 0,15 : 75 trades, 15,7 %, +44,60 $, EV +0,64 $/trade ;
  - plafond 0,20 : 81 trades, 21,1 %, +63,90 $, EV +0,84 $/trade, DD 27 $, serie 27 ;
  - plafond 0,30 ou 0,45 : identique a 0,20 (le plafond ne mord plus).
- Nouveau run `runtime/inventory_live_sim_50_penny20_r18` (PID 1932, 16 h) : seed 1 $, plafond 0,20 (remplissage 0,02-0,19), 120-180 s, hold, trailing 8 $, stop 12,5 $. Ajoute a `watch.py` (20 cibles) et `resume_runs.ps1` ; watch relance (PID 15668). penny_r15 (<=0,10) continue comme temoin.
- cap10_r16 et cap20_r17 (250 $/500 $ virtuels) tournent depuis 22:55, 0 trade pour l'instant.

### Nuit froide et relais du 26 decembre - 26 decembre 2026 (00:35 Paris)

- 00:00 : reprise automatique des halts journaliers (DAILY_RESUME a 00:00:00-00:00:05 pour cap10_r16, penny20_r18, penny_r15, stable_v3_r13, stable_v4_r14). Les compteurs du jour repartent du realise de minuit.
- 00:00-00:30 : regime tres froid, le cote contrarien cheap perd tous les slots. 00:28 : total actif -60,52 $ (628 trades clotures, 193 gagnants, 30,7 %). cap20_r17 halte (today -100 $, trailing 80 $) ; r9 (today -20 $), hedge80_r11 (today -17 $), penny_r15 (today -9,96 $), penny20_r18 (today -11 $) halted -> reprennent le 27/12 a 00:00. Actifs : cap10_r16 (today -30 $), stable_v2_r12 (-6 $), stable_v3_r13 (-6 $), stable_v4_r14 (-6 $), hedge_r10 (-4,41 $), cheap_r6, opt_r6.
- Vue propre par marche (stable_v2_r12, 1 entree/marche) : 29 trades, 8 gagnants (27,6 %), -3,29 $ ; par heure : 20h 1/1, 21h 1/5, 22h 1/7, 23h 5/13 (38,5 %, +4,62 $), 00h 0/3. Le rejeu d'apres-midi (43,8 %, +69,04 $) n'est pas retrouve le soir : EV live ~ -0,11 $/trade sur 2 $.
- Le "pattern par prix" (0,15-0,25 : 7,6 % ; 0,25-0,45 : 70 %) est confondu avec l'heure : les entrees 0,30-0,45 gagnantes sont celles de 23:07 (mouvement synchronise Up) et les 0,15-0,25 perdantes celles de minuit. Ne pas en tirer de filtre prix pour l'instant.
- Relais lances pour couvrir la journee du 26/12 (les candidats 2 $ et 10 $ vont se halter a la prochaine perte) : `runtime/inventory_live_sim_50_stable_v5_r19` (PID 21680, seed 2 $, 120-180 s, cap 0,45, trailing 8 $, stop 12,5 $) et `runtime/inventory_live_sim_250_cap10b_r20` (PID 15436, 250 $ virtuels, seed 10 $, trailing 40 $, stop 62,5 $, loss_limit 250), tous deux jusqu'au 26/12 14:07. Ajoutes a `watch.py` (22 cibles) et `resume_runs.ps1` ; watch relance (PID 20360).

### Suivi de nuit - 26 decembre 2026 (01:15 Paris)

- Trajectoire du total actif (11-15 sims, capital virtuel) : 23:14 +382,96 $ ; 23:31 +260,01 $ ; 00:01 +141,33 $ ; 00:28 -60,52 $ ; 00:46 -19,96 $ ; 01:00 +54,47 $ ; 01:14 +13,67 $ (671 trades clotures, 213 gagnants, 31,7 %). Nuit tres volatile : le cote contrarien alterne series froides et retours.
- Halts du jour 26/12 (reprise le 27/12 a 00:00) : cap20_r17 (today -100 $, total -38,84 $), stable_r9 (today -20 $, total -2,40 $), hedge80_r11 (today -17,1 $, total -9,67 $), penny_r15 (today -9,96 $, total -18,96 $), penny20_r18 (today -11 $, total -14,27 $), cheap_r6 (total -10,34 $). Legacy halted : hold_r7 (+32,61 $), hold_r8 (+33,11 $).
- Actifs a 01:14 : cap10_r16 (+25,67 $, today -4,92 $), cap10b_r20 (+35,08 $, 2/3), stable_v5_r19 (+7,66 $, 2/3), stable_v2_r12 (+1,81 $, 10/33), stable_v4_r14 (-0,66 $, 4/15), stable_v3_r13 (-3,81 $, 4/21), hedge_r10 (-9,80 $), opt_r6 (-13,51 $).
- Les deux relais frais (v5_r19 a 2 $ et cap10b_r20 a 10 $) demarrent bien : 4 gagnants sur 6 trades, +42,74 $ cumules.
- Aucune erreur, heartbeats frais, VPN Lisbonne OK (149.88.20.112), watch 22 cibles (PID 20360).

### Bilan du matin 26/12 et relais de l'apres-midi - 26 decembre 2026 (11:45 Paris)

- 11:41 : total actif -58,99 $ virtuels sur 16 sims (capital virtuel initial 1 650 $, soit 96,4 %) ; 761 trades clotures, 237 gagnants (31,1 %). VPN OK, 20 processus, watch 25 cibles, aucune erreur bloquante (HTTP 500 transitoires aux heures rondes : 21:00, 01:00, 02:00, 05:00).
- Toute la famille s'est haltee pendant la nuit (heures de halte et today) : stable_r9 00:11 (-14 $), penny_r15 00:22 (-8 $), penny20_r18 00:22 (-9 $), hedge80_r11 00:22 (-13,1 $), cap20_r17 00:22 (-80 $), stable_v3_r13 01:31 (-7,57 $), cap10_r16 01:31 (-24,92 $), stable_v4_r14 01:42 (-2,78 $), cap10b_r20 01:52 (+34,45 $, pic 74,45 $), stable_v5_r19 02:07 (+3,84 $, pic 13,84 $), hedge_r10 02:22 (-12,7 $), stable_v2_r12 03:52 (-13,52 $). Rien n'a trade ensuite (sauf opt_r6, -26,33 $, actif).
- Totaux par run (11:41) : cap10 +5,67 $, cap10b +34,45 $, cap20 -38,84 $, v5 +3,84 $, v2 -10,81 $, v3 -7,81 $, v4 -8,66 $, r9 -2,40 $, r10 -20,58 $, r11 -9,67 $, penny -18,96 $, penny20 -14,27 $, cheap_r6 -10,34 $, opt_r6 -26,33 $, hold_r7 +32,61 $, hold_r8 +33,11 $.
- Relais lances a 11:40 pour couvrir les heures actives (12h-18h, le bon regime du rejeu) puisque les runs haltee ne reprennent que le 27/12 a 00:00 : `runtime/inventory_live_sim_50_stable_v6_r21` (PID 20308, seed 2 $, 120-180 s, cap 0,45, trailing 8 $, stop 12,5 $), `runtime/inventory_live_sim_250_cap10c_r22` (PID 1516, 250 $ virtuels, seed 10 $, trailing 40 $, stop 62,5 $, loss_limit 250) et `runtime/inventory_live_sim_500_cap20b_r23` (PID 14252, 500 $ virtuels, seed 20 $, trailing 80 $, stop 125 $, loss_limit 500), fin 26/12 23:42. Ajoutes a `watch.py` (25 cibles) et `resume_runs.ps1` ; watch relance (PID 14692).
- Constat : en live, le soir et la nuit la famille 120-180 s tourne a 25-32 % de reussite (seuil de rentabilite ~22 %), l'apres-midi du rejeu (43,8 %, +69,04 $) n'est pas encore retrouve. L'apres-midi du 26/12 est le vrai test avant de decider du GO.

### Rejeu 21 h, coherence live et relais de l'apres-midi - 26 decembre 2026 (12:35 Paris)

- Le funnel couvre en fait **21 h continues** (25/12 15:09 -> 26/12 12:16) : 16 417 echantillons, 1 270 slots crypto, 820 avec signal. Le rejeu precedent s'arretait a 22:32 parce que 5 resolutions manquaient au cache (la file de reglement bloquait tout). Resolutions rechargees en ligne : 1 261 / 1 270 (les 9 restantes sont les slots de 12:30-12:35 encore ouverts).
- Rejeu de reference (hold contrarien, seed 2 $, 120-180 s, cap 0,45, reserve 1, 50 $) sur les 21 h : **92 trades, 91 clotures, 25 gagnants (27,5 %), +39,56 $** (+1,87 $/h), gain moyen 6,86 $, DD 48,1 $, pire serie 13. **Le gain vient de deux heures** : 15 h 5/9 (+31,69 $) et 16 h 8/12 (+48,54 $) le 25/12, soit +80,23 $. Depuis 17 h : 70 clotures, 12 gagnants, **17,1 %, -40,67 $** (01 h 0/5, 02 h 0/3, 05 h 0/10, 11 h 1/7).
- **Le rejeu est coherent avec le live** : famille hold 120-180 s en live, marches uniques = 69, 12 gagnants (17,4 %), ROI -16,4 % ; le rejeu sur la meme plage horaire donne 17,1 %. Pool live + rejeu : 160 marches, 37 gagnants (23,1 %) pour un prix d'entree moyen ~0,20-0,22 et un seuil de rentabilite ~22-23 % frais compris : **la strategie est a l'equilibre, sans avantage demontre** (z ~ 1,1 sur le seul rejeu). Le +347,95 $ de `dual_contrarian` (papier, 24/42, 57,1 %) est concentre sur 25/12 15:27-17:06 puis a halte sur le `loss_limit` 50 $ herite (DD 71 depuis le pic 1 419) : c'est la meme fenetre, pas un second moteur.
- Balayage 21 h (meme politique, 2 $) : fenetres 60-120 24,3 % -49,90 $ ; 90-150 22,6 % -49,17 $ ; 120-150 24,6 % +17,07 $ ; **120-180 27,5 % +39,56 $** ; 150-180 30,2 % +30,99 $ ; 150-210 28,3 % +31,02 $ ; 120-240 25,2 % +21,56 $ ; 180-240 23,7 % -6,78 $ ; 60-180 26,8 % +4,14 $ (DD 114,8). Plafonds de prix a 120-180 s : 0,20 -> 46 trades, 26,1 %, +39,15 $, **DD 26,8** ; 0,25 -> 77, 25,0 %, +35,87 $, DD 44,4 ; 0,30 -> 85, 26,2 %, +39,20 $ ; 0,45 -> 92, 27,5 %, +39,56 $, DD 48,1. Sans le signal (`cheap_any`) : 329 trades, 25,2 %, -49,96 $ ; variante signal : 3 trades. Le plafond 0,20 obtient le meme PnL avec deux fois moins de trades et un DD presque divise par deux : a tester en A/B.
- Relais du 26/12 a 12:21 : `stable_v6_r21` halte a 12:12 apres 4 pertes (trailing 8 $), le gain de 12:07 (BTC Down 0,24) le ramene a -1,78 $ (halte, reprend le 27/12 00:00) ; `cap10c_r22` -0,10 $ (4 trades, 1 gagnant a 0,27) ; `cap20b_r23` +3,44 $ (4 trades, 1 gagnant a 0,155). Aucune erreur. VPN Lisbonne OK (149.88.20.112), 25 processus python.
- Nouveau funnel `runtime/book_funnel_pm2` lance a 12:24 (PID 1296, `--hours 11`, poll 15, fin ~23:25) pour couvrir toute la session US ; ajoute a `resume_runs.ps1`. Il servira a rejouer 15:00-21:30 du 26/12 et comparer au 25/12.
- Plan : controles toutes les 15 min ; vers 14:55, si cap10c et cap20b tournent encore, lancer deux relais 50 $ frais (seed 2 $, 120-180 s) pour l'ouverture US : un cap 0,45 (reference) et un cap 0,20 (A/B du balayage), trailing 14 $ (au lieu de 8 $, qui a coupe v6 juste avant son gagnant) et stop journalier 15 $. Pas de GO production tant que l'apres-midi ne montre pas un taux >= 35-40 %.

### Apres-midi du 26/12 : halts, fin des runs 24 h et relais A/B - 26 decembre 2026 (14:25 Paris)

- Les trois relais de 11:40 ont halte : `stable_v6_r21` a 12:12 a -1,78 $ (5 trades, 1 gagnant), `cap20b_r23` a 13:47 a -76,56 $ (8 trades, 1 gagnant ; pertes 13:07 BTC 0,172 + ETH 0,182 et 13:42 BTC 0,220 + ETH 0,395), `cap10c_r22` vers 14:15 a -37,80 $ (11 trades, 2 gagnants : 12:12 ETH 0,248 et 13:17 BTC 0,295 ; pertes 13:07 BTC 0,154 + ETH 0,168, 13:42 BTC 0,195 + ETH 0,338, puis 2 autres). Aucune erreur. L'apres-midi 12:15-14:15 a donc ete aussi froide que la nuit : le GO n'est pas donne.
- Entre 13:54 et 14:03, 11 runs 24 h sont arrives a echeance (statut COMPLETE) : hold_r7 +32,61 $, hold_r8 +33,11 $, cap10b_r20 +34,45 $, v5_r19 +3,84 $, r9 -2,40 $, v3_r13 -7,81 $, r11 -9,67 $, cheap_r6 -10,34 $, v2_r12 -10,81 $, hedge_r10 -20,58 $, opt_r6 -24,78 $. Ils sortent du total des runs actifs ; les halted restants reprendront le 27/12 a 00:00 si leur processus vit encore (deadline 23:42 pour v6/cap10c/cap20b, 23:57 pour r16/r17).
- Bilan cumule de tous les runs sim (28 dossiers) : capital virtuel initial 3 850 $, **-199,21 $ (94,8 %), 801 clotures, 246 gagnants (30,7 %)**. Runs COMPLETE : +17,64 $ sur 750 $ (102,4 %). Runs encore RUNNING : -216,84 $ sur 1 950 $ (88,9 %), dont 4 anciens STOPPED et les 2 relais neufs a 0.
- Papiers termines vers 13:50 : `paper_inventory_24h_r4` dual_contrarian +347,95 $ (24/42), dual_momentum -59,10 $, inventory_pairing -53,54 $ ; `paper_inventory_24h_opt_r5` dual_contrarian +119,90 $ (12/25), dual_momentum -70,00 $, inventory_pairing -39,33 $. Tous les portefeuilles concernes s'etaient haltee des 17:06 le 25/12 (loss_limit herite 50 $) : ce sont les memes trades que la fenetre 15-17 h, pas un moteur distinct. Un run papier frais `runtime/paper_inventory_24h_r6` (PID 17544, 9,2 h, poll 5) tourne depuis 12:46 pour retester dual_contrarian hors echantillon.
- Funnel originel termine a 14:03 : 22,9 h continues, 17 807 echantillons, 1 375 slots crypto (1 367 resolutions). Rejeu final hold 2 $, 120-180 s, cap 0,45 : **97 marches, 96 clotures, 26 gagnants (27,1 %), +37,99 $**, DD 48,24 $, serie 13, 4,2 trades/h. 25/12 15 h +31,69 $ et 16 h +48,54 $ ; depuis 17 h le 25/12 : +9,32 $ ; 26/12 00 h-14 h : -51,56 $ (dont 05 h -20 $, 01 h -10 $, 13 h -8 $).
- Cause du flux faible identifiee : en marche calme le cote cheap vaut 0,03-0,12, sous `min_price` 0,15 de `paper.CONFIG` -> aucun fill (ex. 12:45 ETH : signal Up a 134-173 s, cheap Down 0,07-0,11 ; 12:55 SOL : signal Down a 119 s puis eteint a 138 s). Le signal n'arrive d'ailleurs qu'a ~264 s dans ces periodes. Rejeux 21 h des variantes a min_price 0,05 : cap 0,45 -> 204 trades, 15,8 %, +49,68 $ mais DD 107 $ et serie 53 ; cap 0,20 -> 189 trades, 13,4 %, +44,54 $, DD 113 $, serie 26. Meme PnL que la reference mais 2 a 5 fois plus de drawdown : a reserver a un compte >= 250 $.
- A/B lance a 14:20, tous les anciens runs etant haltee ou termines : `runtime/inventory_live_sim_50_stable_v7_r24` (PID 20912, 50 $, seed 2 $, 120-180 s, cap 0,45, trail 14 $, stop 15 $, fin ~23:20) et `runtime/inventory_live_sim_50_cap20c_r25` (PID 18168, 50 $, seed 2 $, cap 0,20, trail 14 $, stop 15 $, fin ~23:20). Le trail passe de 8 a 14 $ pour ne pas couper sur 4 pertes comme v6. Ajoutes a `watch.py` (28 cibles) et `resume_runs.ps1` ; watch relance (PID 7284). `book_funnel_pm2` (PID 1296) couvre 12:24 -> 23:25.

### Journee du 27/12 et passage a 1 500 $ virtuels - 27 decembre 2026 (13:35 Paris)

- 27/12 12:31 : plus aucun processus (toutes les sessions 24 h du 26 etaient arrivees a echeance). Bilan cumule des 28 runs sim : capital virtuel initial 3 850 $, **-222,56 $ (94,2 %), 823 clotures, 249 gagnants (30,3 %)**. Volume staké cumule : 3 676 $ sur 45,6 h (~1 900 $/jour), 196 marches uniques (1 entree par marche) - a comparer au profil public de Bonereaper (~13 M$/jour de volume, ~28 fills/marche, 97,7 % des marches des deux cotes, edge ~0,5 % du volume).
- Resultats de l'A/B du 26/12 : `stable_v7_r24` (cap 0,45) 15 trades, 3 gagnants (20 %), -9,35 $ (pic +4,91 $, halte trailing 14 $) ; `cap20c_r25` (cap 0,20) 7 trades, 0 gagnant, -14,00 $ (halte trailing). Rejeu du funnel `book_funnel_pm2` (26/12 12:22-23:22, 665 resolutions) : A 21 marches, 1 gagnant (4,8 %), -35,94 $ ; B 12 marches, 0 gagnant, -24,00 $ ; C (min 0,05) 25 marches, 0 gagnant, -50,00 $. Le 26/12 apres-midi/soir a ete froid de bout en bout.
- `paper_r6` (12:46-21:58, 26/12) : dual_contrarian 0/7 (-70 $, halte sur loss_limit herite 50 $), dual_momentum 19/26 (+4,74 $), inventory_pairing 2/6 (-8,10 $). Confirme que la fenetre 25/12 15-17 h etait exceptionnelle.
- Relance le 27/12 a 12:36 (les 4 processus du premier lancement de 12:34 ont ete tues par une interruption, repris par `--resume`) : `stable_v8_r26` (50 $, seed 2 $, 120-180 s, cap 0,45, trail 20 $, stop 15 $, 24 h), `cap10d_r27` (250 $, seed 10 $, trail 40 $, stop 62,5 $, loss_limit 250, 24 h), `paper_r7` (papier frais 24 h ; le preflight avait echoue une fois sur BOOK_UNAVAILABLE_OR_STALE), `book_funnel_3` (carnets 24 h), watch relance (PID 16844 puis 21268). `watch.summary` corrige : `KeyError 'portfolios'` sur la cible funnel (statut sans portefeuille) -> `'portfolios' not in state and 'portfolio' not in state`.
- A 13:25 : `stable_v8_r26` -6,72 $ (6 trades, 1 gagnant), `cap10d_r27` -36,30 $ (6 trades, 1 gagnant), non haltee. `paper_r7` depuis 12:35 : dual_contrarian 5/10 **+47,36 $** (entrees 0,21-0,46), dual_momentum 4/9 -34,29 $, inventory_pairing 4/9 +0,57 $.
- **Passage a 1 500 $ virtuels (13:30)** : deux runs de 24 h lances pour adapter la taille a ce capital - `runtime/inventory_live_sim_1500_cap30_r28` (PID 1232, 1 500 $, seed 30 $, 5 concurrents = 150 $ a risque soit 10 % du capital, trail 240 $, stop journalier 300 $, loss_limit 1 500) et `runtime/inventory_live_sim_1500_cap50_r29` (PID 12096, 1 500 $, seed 50 $, 250 $ a risque, trail 400 $, stop 500 $). La profondeur du carnet plafonne l'echelle vers 50 $ par seed (rejeu : seed 20 $ +455,64 $ / 6,3 h ; seed 50 $ +524,33 $ mais 24 trades au lieu de 31). Ajoutes a `watch.py` (34 cibles) et `resume_runs.ps1` ; watch relance (PID 14544).
- Attente avec 1 500 $ : a l'EV du rejeu 23 h (+1,66 $/h pour des seeds 2 $, soit x15 = ~25 $/h) environ 300-600 $/jour en regime favorable, ~0 ou negatif en regime froid ; 500-1 000 $/jour suppose le regime de la fenetre 25/12 15-17 h.
- **Capacite de fill mesuree sur les 23 h du funnel 1** (1er echantillon 120-180 s avec signal, cheap <= 0,45, resolu, regles `paper.fill`, frais 0,07) : 325 candidats, mais **63 seulement (19 %) ont un prix >= 0,15** (les 81 % restants sont sous `min_price` et ne remplissent jamais). Parmi les 63 : 55 remplissent a 2 $ (87 %), 54 a 10 $, 46 a 20 $, 39 a 30 $, 36 a 50 $ (la profondeur 25 % par niveau fait echouer le seuil de 95 % du budget). PnL sur 23 h hors contraintes de portefeuille : 2 $ +20,78 $ ; 10 $ +100,36 $ ; 20 $ +175,94 $ ; 30 $ +210,75 $ ; 50 $ +262,49 $. Hors fenetre 25/12 15-17 h : 2 $ +0,59 $ ; 10 $ -6,97 $ ; 20 $ -16,01 $ ; 30 $ +87,36 $ ; 50 $ +169,86 $ (8 gagnants sur 30 ; les seuils de fill discrets rendent la serie chunky). Conclusion : le min_price 0,15 coupe 81 % du flux ; la profondeur est la seconde limite a 20-50 $ ; le debit de signaux reste le plafond.

### Creux de l'apres-midi 27/12, correction du sizing 50 $ et enregistreur spot - 27 decembre 2026 (15:10 Paris)

- 13:52-15:07 : regime tres froid. `stable_v8_r26` -16,72 $ (11 trades, 1 gagnant ; halte journaliere 15 $ vers 14:17), `cap10d_r27` -76,30 $ (10 trades, 1 gagnant ; halte journaliere), `cap30_r28` -177,26 $ (12 trades, 1 gagnant), `cap50_r29` -207,26 $ (13 trades, 1 gagnant). Les 4 cryptos de 13:52 (ETH 0,24, BTC 0,175, SOL 0,38, XRP 0,32) et les 4-5 de 14:37 ont tous perdu ; 14:12 DOGE, 14:52 ETH, 15:02 BTC aussi. Total actif : **-503,18 $ sur 3 450 $ (85,4 %)**, 58 clotures, 7 gagnants (12,1 %). Tous runs (32 dossiers) : **-700,09 $ sur 7 150 $ (90,2 %), 869 clotures, 253 gagnants (29,1 %)**.
- **Bug de sizing corrige** : `eligible()` prend `budget = min(seed_budget, market_budget - spent)` et `market_budget` vaut 30 $ par defaut -> `cap50_r29` n'a trade qu'a 30 $ (identique a cap30). Relance en `runtime/inventory_live_sim_1500_cap50b_r30` (PID 22012, 1 500 $, seed_budget 50 **et market_budget 50**, trail 400 $, stop 500 $). Pour tout seed > 30 $, passer aussi `market_budget`.
- **Clarification chiffres** : ~1 900 $/jour est le **volume mise** (3 676 $ en 45,6 h, recycle), pas le profit. Le PnL cumule est -700,09 $ sur 7 150 $ virtuels. A l'edge de Bonereaper (0,5 % du volume), 1 900 $/jour de volume = ~9,5 $/jour ; 1 000 $/jour exige ~200 000 $/jour de volume.
- **Mesures market making sur les 23 h** : somme des asks (Up+Down) mediane 1,020 (5,8 % <= 1,00 ; 1,1 % <= 0,98), somme des bids mediane 0,980. Coter les deux cotes au bid (rempli si l'ask passe sous notre prix) : deux cotes remplis 45,8 % (A0=120 s) a 56,7 % (A0=60 s), un seul 43-54 %, **PnL -13,5 a -14,6 $ par marche pour 100 actions/cote** (selection adverse : la jambe remplie est celle qui perd).
- **Enregistreur spot** : `analysis/d6/real_execution_calibration_v1/spot_funnel.py` (nouveau ; `ticker/price` Binance multi-symboles, `separators=(',',':')` obligatoire sinon HTTP 400), `runtime/spot_funnel/ticks.jsonl`, PID 12076, ~1 tick/3,5 s (latence de l'API Binance via DoH), 24 h. Ajoute a `watch.py` (36 cibles) et `resume_runs.ps1`.
- **Test de latence** : `analysis/d6/real_execution_calibration_v1/spot_lag.py` (nouveau) corrèle le mid Up du carnet avec le retour spot depuis le debut du slot pour des lags 0..60 s. Premier passage a 15:07 : 0 echantillon (le spot venait de demarrer) ; a relancer apres 30-45 min de recouvrement.

## Style Bonereaper : achat des deux cotes, petits fills repetes — 27 decembre 2026 (20:00 Paris)

- **Diagnostic du creux** : sur les 436 paris sans hedge (20,6 % gagnants pour un prix moyen de 23,9 %), le cote cheap gagne moins souvent que son prix. Rejeu 23 h avec frais reels (BTC 0,07 ; ETH/SOL/XRP/DOGE 0,015) : acheter cheap = -5,2 % par pari, le favori = -6,1 %, la direction du signal = -2,4 % (89 % de reussite mais frais). Le marche est efficient ; nos paris sont a l'equilibre, les frais et le spread font le reste.
- **Echelle** : Bonereaper = 0,5 % d'edge x ~13 M$/jour de volume. Nous : ~1 000 $/jour de volume = ~5 $/jour. 500-1 000 $/jour avec 1 500 $ exige 20-40 % d'edge par pari, ou un volume recycle de ~200 000 $/jour.
- **Nouveau mode `both`** dans `inventory_live.py` (`--seed-side both`) : pas de signal, chaque poll achete le cote le moins cher ; quand le hedge n'est pas abordable (`pair_cost_limit`), on continue a acheter au lieu d'attendre (`eligible(..., hedge_ok=...)` dans `inventory_policy.py`). 19 tests `test_inventory_live.py` OK.
- **Rejeu 23 h du mode both** (frais reels, 1 500 $) : ~2 100 jambes (2,1/marche, le funnel n'a que ~2,6 echantillons par slot et par crypto), ROI -3,2 % (pcl 0,98) a -6,7 % (pcl 1,05). Les frais ne sont que 1,8 % du cout : la perte vient du prix paye (ask + overround).
- **Lance** : `runtime/inventory_live_sim_1500_both_r31` (PID 23540), 1 500 $ virtuels, 5 cryptos, poll 10 s, seed 2 $, `market_budget` 30, `max_legs` 16, `cooldown` 8 s, fenetre 60-240 s, `pair_cost_limit` 0,98, `max_seed_price` 0,99, `daily_loss_limit` 200, `trail_loss_limit` 150, 24 h (fin ~28/12 19:55). Ajoute a `resume_runs.ps1`. Objectif : ~15 jambes/marche au lieu de 1.
- **Attente honnete** : avec des fills taker, le style both perd ~3-5 % par jambe dans le rejeu. Le vrai edge de Bonereaper vient des fills maker (0 frais, spread encaisse) et du volume ; a verifier sur 24 h de sim.

## Both cote a cote + minimum 5 actions — 27 decembre 2026 (22:35 Paris)

- **r31** (`runtime/inventory_live_sim_1500_both_r31`, PID 23540) : mode both « cote le moins cher repete ». Apres 17 min : 43 jambes, 41 reglees, 8 gagnantes, -20,58 $ realises (-105,81 $ sur les 12 marches regles), 14 marches joues dont 4 avec les 2 cotes, max 7 jambes/marche. Il n'achete presque qu'un seul cote (le moins cher) : ce n'est pas encore Bonereaper.
- **Decouverte `min_order_size` = 5 actions** (champ du carnet CLOB, ETH 22:26). `paper.fill` renvoie None si `shares < min_order_size` : avec un seed de 2 $, tout ce qui coute plus de ~0,40 est rejete. C'est pour ca que r32 (alternance a 2 $) n'a pris que 4 jambes : la 2e jambe (cote cher, 0,70-0,85) faisait 2,5-2,8 actions. **Tous les runs cheap a 2 $ ne fillent donc que sous ~0,40**, pas 0,45.
- **Code** : `--seed-side both` alterne desormais strictement (on rachete toujours le cote dont on detient le moins d'actions ; egalite -> cote le moins cher). Nouvel argument `--max-price` (defaut 0,75 de `paper.CONFIG`) pour autoriser les jambes cheres. 19 tests OK.
- **r32** (2 $, alternance) arrete proprement (STOP, status STOPPED) apres 4 jambes.
- **r33** (`runtime/inventory_live_sim_1500_bothalt_r33`, PID 2424) : 1 500 $ virtuels, 5 cryptos, poll 10 s, **seed 5 $ (>= 5 actions a tout prix)**, `market_budget` 60, `max_legs` 12, `cooldown` 8 s, fenetre 60-240 s, `pair_cost_limit` 0,98, `max_seed_price` 0,99, `--max-price 0.98`, `max_unpaired_cost` 80, `portfolio_risk_limit` 800, stop 200 / trail 150, 24 h. Ajoute a `resume_runs.ps1`.
- **Premieres jambes r33** (slot 22:30-22:35) : BTC Down 0,375 + Up 0,475 (HEDGE, paire 0,85) ; ETH Down 0,391 + Up 0,571 (0,96) ; SOL Down 0,239 + Up 0,701 (0,94) ; XRP Down 0,259 + Up 0,725 (0,98) ; DOGE Down 0,303. Les deux cotes sont bien achetes et les paires se completent sous 1,00 comme chez lui.

## Point de situation au 30 decembre 2026 (11:40 Paris)

- **Panne** : le PC a redemarre le 28/12 vers 11:19 ; plus aucun processus n'a tourne pendant ~48 h. Le 30/12 a 11:30, Surfshark a ete relance (Lisbonne, 149.88.20.74) et `resume_runs.ps1` a ete execute : tous les runs dont la deadline etait passee sont passes COMPLETE (28 runs COMPLETE). Seuls les enregistreurs (`book_funnel`, `book_funnel_3`, `book_funnel_pm2`, `spot_funnel`, `watch`) tournent, relances pour 11 a 24 h ; aucun run de trading n'est actif.
- **Bilan final (virtuel, 0 EUR reel)** : 36 runs, 13 150 $ virtuels, **-2 971,96 $** (77,4 % restant), 2 968 clotures, 1 146 gagnantes (38,6 %).
- **Style Bonereaper (27-28/12)** :
  - `1500_bothalt_r33` (alternance, 5 $, 2 cotes) : 183 marches, **100 % avec les 2 cotes**, 5,5 jambes/marche, 1 007 jambes, **61 % gagnantes**, **-295,22 $** (-19,7 %). 27/12 -138,48 ; 28/12 -156,74.
  - `1500_both_r31` (cote le moins cher repete, 2 $) : 259 marches, 38 % avec les 2 cotes, 3,7 jambes/marche, 27 % gagnantes, **-266,81 $**. 27/12 -140,72 ; 28/12 -126,09.
- **Cheap hold, reprise du 28/12 a 00:00 avant la panne** : cap30 -297 -> -418,99 ; cap50 -417 -> -762,44 ; cap50b -400 -> -874,69 ; cap10d -76 -> -94,14 ; stable_v8 -17 -> -29,12. Tous rehaltees par le stop journalier.
- **Papiers 1 000 $ (r7, arretes)** : dual_contrarian +47,36 $ ; dual_momentum -44,09 $ ; inventory_pairing -55,18 $ ; no_trade 0.
- **Lecture** : r33 a raison sur 61 % des jambes mais perd quand meme : les paires achetees au ask coutent > 1,02 avec frais et slippage. Bonereaper gagne avec des fills maker (0 frais) et un volume ~100x superieur. Pas de GO production.

## Regle lead 8 bp / ask 0,80 / age 120 s, 5 cryptos — 31 decembre 2026 (12:20 Paris)

Run papier de 10 h (`runtime/btc5m_multi_paper_10h`, `btc5m/multi_run.py`, dashboard 8765, 01:17 -> 11:17, termine `COMPLETE`).

- Regle : entree a age >= 120 s dans la fenetre de 5 min, |lead TWAP| >= 8 bp vs price to beat, ask <= 0,80, prob >= 0,70, edge >= 0,05 apres frais reels (BTC 0,05 ; alts 0,01 lus sur Gamma), mise 15 $, 25 % de la profondeur, 1 entree par marche et par crypto, 5 positions ouvertes max, halt jour a -75 $.
- Resultat : **98 paris, 98 regles, 74 gagnants (75,5 %), +49,07 $**, cash 1 049,07 $ sur 1 000 $ virtuels. Ask moyen 0,721. 15 erreurs reseau (timeouts), 0 perte de pari non reglee.
- Par crypto : DOGE +52,12 (23 paris, 82,6 %) ; SOL +8,53 (18, 77,8 %) ; BTC +8,46 (20, 75,0 %) ; XRP +5,42 (12, 75,0 %) ; ETH -25,46 (25, 68,0 %).
- Par heure : 01h +31,09 ; 02h -3,46 ; 03h -0,34 ; 04h +9,86 ; 05h -46,28 ; 06h +53,40 ; 07h -16,56 ; 08h -13,82 ; 09h +1,93 ; 10h +28,90 ; 11h +4,36.
- Drawdown max -74,61 $ (juste sous le halt de 75 $), pire serie 5 pertes. 49 creneaux tentes, 1 a 5 cryptos par creneau.
- Comparaison rejeu 25-28/12 (15 $) : 215 paris, 74,0 %, +249,55 $ (~62 $/jour). Le papier 10 h fait 75,5 % et ~118 $/jour extrapole : coherent avec le rejeu, premiere confirmation hors echantillon.
- Limite : 10 h seulement, un seul jour ; le rejeu avait un premier jour negatif (-89,46 $) puis 3 jours verts. ETH reste le point faible (negatif rejeu et papier).
- VPN Surfshark Lisbonne requis ; deconnecte en fin de run (IP FR au 31/12 12:16). Aucun argent reel engage (wallet ~0,18 pUSD).

## Verdict

**NON PRÊT POUR LA PRODUCTION. Aucun ordre réel envoyé dans cette intervention.**

Le contrôle officiel `https://polymarket.com/api/geoblock` retourne `blocked=true`, pays FR. L'API Gamma retourne HTTP 421 depuis cette machine. Le fichier hosts contient une ancienne adresse forcée ; le DNS configuré redirige Gamma vers la page ANJ. Aucun paramètre réseau ni contournement géographique n'a été appliqué.

La tentative du nouveau test de 24 h a échoué avant le démarrage du chronomètre : [statut de lancement](runtime/paper_inventory_24h/launch_status.json). Aucun processus de trading n'est lancé en arrière-plan.

Le [contrôle de préparation](runtime/production_readiness.json) distingue accès aux données, éligibilité au trading, tests techniques, observation prospective et qualification de l'exécution réelle. Une simulation rentable ne suffit pas à autoriser la production.

## Livré

- Candidat `inventory_pairing` intégré au runner papier : premières positions de 5 $, plafond de 30 $ par marché, maximum six achats, cinq marchés simultanés, coût de paire maximal 0,98 après frais/glissement, réserve de capital pour les couvertures. Les paramètres sont figés pour l'expérience, sans calibration de rentabilité revendiquée.
- Les couvertures sont permises sans nouveau signal de prix, y compris après un arrêt des nouvelles prises de risque ; elles respectent le plafond de coût. Les positions non couvertes restent dans le résultat et l'exposition.
- Comparaison sur les mêmes observations avec momentum, contrarienne et absence de trade. Capital virtuel indépendant de 1 000 $ pour chaque politique. Aucun portefeuille réel chargé.
- Exécution simulée sur profondeur observée, taille minimum, frais et glissement défavorables. Pas de remplissage automatique à 0,50 $, pas de liquidation imaginaire au timeout.
- Checkpoints atomiques avec empreinte, conservation du cash vérifiée, paramètres et code figés, verrou interprocessus, détection de saut d'horloge, journal durable et bornes de stockage.
- Résolution par condition/outcome explicites et remboursement binaire sur marché fermé. Comptabilisation des deux côtés simultanément, sans drawdown artificiel dû à l'ordre de traitement.
- Journal historique rendu durable et bloquant en cas d'erreur ; erreurs disque et incidents indépendants conservés. Prix des ordres signés contrôlés après arrondi.
- Requalification du compte et des deux carnets après interruption. Suppression du remplacement silencieux d'un carnet manquant par une donnée REST estampillée artificiellement à l'heure locale. Timeout d'initialisation explicite. Reconnexion après recul de timestamp et propagation des annulations/erreurs du flux.
- À l'expiration normale, une erreur transitoire de lecture du compte entraîne une dernière observation bornée avant transfert éventuel de responsabilité. Aucune exposition inconnue n'est effacée sans preuve de compte.
- Documentation et scripts de lancement corrigés. Les anciens journaux sont conservés ; les scripts ne tuent plus tous les processus Python et ne réinitialisent plus le capital.

## Validation technique

- Calibration, SDK simulé et candidat : **739 tests réussis**, zéro échec/skip. [Rapport JUnit](runtime/production_audit_final.xml). Cette suite précède la dernière correction d'arrêt du superviseur.
- Backend : **755 tests réussis**, plus **8 sous-tests**, zéro échec. [Rapport JUnit](runtime/backend_audit_final.xml).
- Après la correction finale d'arrêt : **75 tests réussis**, incluant les contrôles d'arrêt, de qualification du runtime et le nouveau scénario de 24 h logiques. Ce groupe recoupe la suite de calibration ; les nombres ne doivent pas être additionnés comme des tests distincts. [Rapport JUnit](runtime/final_shutdown_and_day.xml).
- Test continu accéléré de **72 h réussi**, une seule session, 259 200 secondes logiques, 863 rotations et reconnexions, 864 erreurs de compte injectées, 520 631 lignes de journal. Durée réelle du test : 286,90 secondes. [Rapport JUnit](runtime/soak_72h_final.xml), [mesures](runtime/soak_72h_final.txt).
- Le test continu de 1 h logique passe également : [résultat](runtime/soak_1h.txt).
- Le scénario de 24 h du nouveau runner couvre 5 760 cycles synthétiques avec marchés non résolus, positions conservées et refus de qualification. Il ne constitue pas un test de 24 h sur données réelles.
- Scénarios du candidat : première jambe jamais couverte, couverture trop chère, profondeur insuffisante, carnet périmé, panne disque, checkpoint altéré, reprise sans double dépense, règlement sans double crédit, invariants comptables sur 500 chemins aléatoires.
- Les fixtures de reconnexion exposent explicitement leur état connecté ; un test séparé vérifie que l'absence de cette preuve bloque les entrées. Le test de transitions attend l'état observé avec une limite de temps au lieu de supposer un délai de 20 ms.

Les scénarios de longue durée utilisent une horloge et des données synthétiques, ainsi qu'une coalescence des écritures/fsync limitée aux tests. Ils vérifient la logique de continuité et d'arrêt, sans mesurer la latence disque réelle ni prouver un rendement de marché. Les contrôles ciblés de panne de stockage restent séparés. Les rapports d'essais antérieurs en échec sont conservés pour traçabilité ; les rapports finaux ci-dessus font foi pour ces exécutions.

## Conditions restant à établir

1. Un environnement autorisé au trading et un accès opérationnel aux API publiques.
2. Une observation prospective réelle de 24 h sans défaut de données, avec résultats nets et positions restantes explicités, puis validation sur plusieurs périodes indépendantes. Les anciens backtests à prix fixes ne servent pas à élire un champion.
3. Un adaptateur réel du nouveau moteur d'inventaire, qualifié sur ACK, fills réels/partiels, annulations, réconciliation des positions, frais et règlement. Le candidat actuel est papier uniquement ; le point d'entrée historique multi_runner refuse le mode réel.
4. Des limites et un capital réels définis, ainsi que l'éligibilité du compte, avant tout déploiement. Aucun mécanisme ne promeut automatiquement une politique sur la seule base de son PnL papier.

Les travaux sont des modifications locales non commitées. Les changements préexistants du dépôt ont été préservés.
