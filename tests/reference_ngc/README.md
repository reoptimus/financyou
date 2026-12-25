# Référence Nos Gestes Climat

`outputs.json` contient des sorties du modèle public
[Nos Gestes Climat](https://www.npmjs.com/package/@incubateur-ademe/nosgestesclimat)
5.5.0 (ADEME, licence MIT). `tests/test_household_footprint.py` y compare notre calcul.

Pour le régénérer, dans un répertoire hors du dépôt :

```bash
npm install --ignore-scripts publicodes@1 @incubateur-ademe/nosgestesclimat@5.5.0
cp <dépôt>/tests/reference_ngc/generate.mjs . && node generate.mjs > outputs.json
```

La CI ne lance pas Node : elle lit le fichier versionné.
