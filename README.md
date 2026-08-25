# VM Anomaly Detection — Delice Danone Monitoring

Pipeline de monitoring et détection d'anomalies pour un parc de VMs Hyper-V, construit dans le cadre d'un stage de fin d'études en Data Science. Collecte via l'API Zabbix, injection d'anomalies contrôlées, modèle Isolation Forest évalué contre des événements réels, dashboard live.

## Résultats clés

| Métrique | Valeur |
|---|---|
| F1-score (Isolation Forest) | 0.65 |
| Recall | 93.6% |
| Precision | 50.2% |
| Disponibilité (3 VMs) | 100% |
| Événements d'anomalie injectés | 16 (6 scénarios × 3 VMs) |

## Architecture

```
Zabbix API ──▶ collect_metrics.py ──▶ metrics.db
                                          │
inject_anomaly.ps1 ──▶ anomalies_log.csv │
                                    │     │
                                    ▼     ▼
                          build_labeled_dataset.py
                                    │
                                    ▼
                           labeled_dataset.csv
                                    │
                     ┌──────────────┴──────────────┐
                     ▼                              ▼
          train_and_save_model.py         train_anomaly_model.py
          (production — utilisé            (exploration — comparaison
           par app.py)                      de features, hors-ligne)
                     │
        model.joblib, norm_stats.json,
              static_eval.json
                     │
                     ▼
                  app.py (Flask)
                     │
                     ▼
              dashboard.html (live)
```

## Ordre d'exécution

**1. Collecte continue**
```
python collect_metrics.py
```
Interroge l'API Zabbix, écrit dans `metrics.db`. À lancer en tâche planifiée (toutes les 1-10 min), tourne en continu.

**2. Injection d'anomalies (répété plusieurs fois, VMs différentes/scénarios différents)**
```powershell
.\inject_anomaly.ps1 -VM vm1 -Scenario CpuSpike -DurationSeconds 180
```
Stresse une VM via PowerShell Direct, log l'événement dans `anomalies_log.csv` (horodatage UTC).

**3. Construction du dataset labellisé**
```
python build_labeled_dataset.py
```
Joint `metrics.db` + `anomalies_log.csv`, corrige automatiquement le décalage d'horloge entre les deux sources, exclut les items connus comme défaillants (voir Limitations). Produit `labeled_dataset.csv`.

**4. Entraînement du modèle de production**
```
python train_and_save_model.py
```
Entraîne l'Isolation Forest sur `labeled_dataset.csv` (non-supervisé — entraîné uniquement sur les lignes normales). Sauvegarde `model.joblib`, `norm_stats.json` (stats de normalisation par VM), `static_eval.json` (métriques d'évaluation). **Requis avant de lancer `app.py`.**

**5. Dashboard live**
```
python app.py
```
Sert `dashboard.html` sur `http://localhost:5000`. Lit `metrics.db` en direct (rafraîchi toutes les 30s), score les données récentes avec le modèle sauvegardé, calcule la disponibilité en direct. Les métriques d'évaluation (precision/recall/F1) restent celles calculées à l'étape 4 (nécessitent des labels, ne peuvent pas être recalculées en live sans nouveaux événements injectés).

**6. Disponibilité seule (optionnel, indépendant du modèle)**
```
python availability_rate.py
```
Calcule le taux de disponibilité par VM directement depuis `metrics.db` (item `state`). Indépendant du pipeline de modélisation.

## Fichiers

| Fichier | Rôle |
|---|---|
| `collect_metrics.py` | Collecteur Zabbix API → SQLite |
| `inject_anomaly.ps1` | Injecteur d'anomalies CPU/RAM (PowerShell Direct) |
| `build_labeled_dataset.py` | Jointure métriques + événements → dataset labellisé |
| `model_common.py` | Feature engineering partagé (entraînement + app live) |
| `train_and_save_model.py` | Entraînement du modèle de production |
| `train_anomaly_model.py` | Exploration / comparaison de features (hors production) |
| `app.py` | Serveur Flask, API live, sert le dashboard |
| `dashboard.html` | Dashboard interactif (KPIs, disponibilité, chronologies, évaluation) |
| `availability_rate.py` | Calcul de disponibilité autonome |
| `check_health.py` | Vérifie que le collecteur tourne correctement |
| `inspect_metrics.py` | Inspection ad hoc de `metrics.db` |

## Limitations connues

- **`vm3` — métrique mémoire non fiable** : un défaut des composants d'intégration Hyper-V empêchait toute remontée réelle de `VM Memory Usage Percent` sur cette VM (valeur figée en continu). Diagnostiqué via `Get-VMMemory`, `sfc`/`DISM` (bloqué par manque d'espace disque sur la VM). Les événements RAM concernant `vm3` sont exclus du jeu de données étiqueté.
- **Precision modérée (50%)** : le modèle privilégie le recall (93.6%) — cohérent avec un cas d'usage de monitoring où rater une vraie anomalie coûte plus cher qu'une fausse alerte.
- **Dataset d'évaluation limité** : 16 événements injectés sur ~10 jours. Suffisant pour un POC, pas pour des garanties de production.

## Dépendances

```
pip install flask pandas scikit-learn joblib
```

## Archives

`archives/` contient les setups de labo antérieurs (`windows-server-zabbix-lab/`, `Zabbix prod setup/`), conservés pour référence, hors pipeline actif.# vm-anomaly-detection
