# CAC 40 et CAC 40 GR, clôtures de fin d'année

`cac40_cloture_fin_annee.csv` : dernière clôture de chaque année civile.

- `cac40_close` : indice CAC 40 (dividendes non réinvestis), 1987-2025, extrait
  d'un export quotidien de type Stooq (`cac_d.csv`) fourni par Sébastien Gallet
  le 2026-12-14.
- `cac40_gr_close` : indice CAC 40 GR (dividendes bruts réinvestis, PX1GR),
  1987-2015, clôture du mois de décembre d'un export mensuel de type Yahoo
  (`PX1GR.PA_1mo`) fourni le même jour. L'export s'arrête en décembre 2015 puis
  saute à décembre 2026 : 2016-2025 manquent, d'où les cases vides.

Base commune : 1 000 au 31/12/1987. Seules ces clôtures annuelles sont
conservées dans le dépôt ; les séries quotidienne et mensuelle (cotations
Euronext redistribuées par des tiers, conditions de réutilisation non vérifiées)
ne le sont pas.

Lu par `examples/estimate_equity_parameters.py`.
