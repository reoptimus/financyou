"""
Recalcule, depuis le code courant, tous les chiffres, tableaux et figures du papier.

Une seule commande, graine 42 partout :

    python examples/paper_results.py [--out outputs/paper] [--quick] [--only ÉTAPE ...]
                                     [--compare ANCIEN_DOSSIER]

Chaque étape est un script de ``examples/`` lancé tel quel ; sa sortie console
est gardée dans ``ÉTAPE.log``. ``manifest.json`` note le commit, la durée et
l'empreinte SHA-256 de chaque fichier produit : deux exécutions sur le même
commit et la même pile logicielle donnent les mêmes empreintes.

``--quick`` réduit les tailles d'échantillon pour vérifier en quelques minutes
que tous les scripts tournent encore (CI des PR). Ses chiffres ne sont PAS ceux
du papier ; le manifeste le dit (``"quick": true``).

``--compare`` liste les fichiers dont l'empreinte a changé par rapport au
manifeste d'un dossier précédent : ce sont les chiffres à relire.

Toutes les données lues sont versionnées dans le dépôt ; aucune étape n'a
besoin d'un fichier extérieur.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

EXAMPLES = Path(__file__).resolve().parent

# (nom, script, arguments du papier, arguments rapides --quick)
STEPS: list[tuple[str, str, list[str], list[str]]] = [
    ("gse", "paper_gse_exhibits.py", [],
     ["--scenarios", "200", "--martingale-scenarios", "1000"]),
    ("agents_calage", "paper_agent_tables.py", [], ["--n", "200"]),
    ("tax_gap_stochastic", "paper_tax_gap.py", ["--mode", "stochastic"], ["--mode", "stochastic", "--scenarios", "200"]),
    ("tax_gap_simple", "paper_tax_gap.py", ["--mode", "simple"], ["--mode", "simple", "--scenarios", "200"]),
    ("retirees", "check_retirees.py", [], ["--n", "200"]),
    ("benchmark_csp", "compare_benchmark_csp.py", [], ["--n", "20"]),
    ("rho_estimate", "estimate_re_rate_correlation.py", [], []),
    ("sensitivity_rho", "sensitivity_gse.py", ["--parameter", "re_rate_correlation"],
     ["--parameter", "re_rate_correlation", "--scenarios", "50"]),
    ("sensitivity_hw_sigma", "sensitivity_gse.py", ["--parameter", "hw_volatility"],
     ["--parameter", "hw_volatility", "--scenarios", "50"]),
    ("reform", "run_reform_experiment.py", ["--n", "1000"], ["--n", "2", "--scenarios", "100"]),
    # Réforme de l'abattement AV, l'AV évaluée au montant qu'elle reçoit et rachetée sur la
    # durée de retraite du foyer (PR #178, choix de seb du 2026-12-14).
    # 200 foyers par CSP : l'AV à l'échelle de l'enveloppe coûte ~4,5 s par foyer
    # (recherche sur grille de la part d'AV), soit ~1 h 45 ; 1 000 foyers prendraient ~9 h.
    ("reform_av_scale", "run_reform_experiment.py",
     ["--n", "200", "--at-wrapper-scale", "--withdrawal-years", "retraite",
      "--variants", "av_abattement_0", "av_abattement_x0.5", "av_abattement_x2"],
     ["--n", "2", "--scenarios", "100", "--at-wrapper-scale", "--withdrawal-years", "retraite",
      "--variants", "av_abattement_0", "av_abattement_x0.5", "av_abattement_x2"]),
    # Part de l'AV dans l'optimum avec sa valeur de transmission ; foyers sans enfant :
    # neveux et nièces (cas central, seb 2026-12-18).
    ("life_insurance_bequest", "run_life_insurance_bequest.py",
     ["--childless-heirs", "nephews_nieces"],
     ["--n", "2", "--scenarios", "100", "--childless-heirs", "nephews_nieces"]),
    # Successions et héritiers (§ 9) ; variante Ehpad 5 ans SANS SOURCE (seb 2026-12-23).
    ("bequests", "run_bequests.py", [], ["--n", "20"]),
    ("bequests_ehpad5", "run_bequests.py", ["--care-home-years", "5"],
     ["--n", "20", "--care-home-years", "5"]),
]
OUT_FLAG = {"gse": "--out", "agents_calage": "--out", "tax_gap_stochastic": "--out", "tax_gap_simple": "--out",
            "life_insurance_bequest": "--out"}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def git_commit() -> str:
    try:
        return subprocess.check_output(["git", "-C", str(EXAMPLES), "rev-parse", "HEAD"], text=True).strip()
    except (OSError, subprocess.CalledProcessError):
        return "inconnu"


def target(out: Path, name: str) -> Path:
    """Fichier ou dossier où l'étape écrit ses résultats (les autres n'écrivent que leur journal)."""
    if name.startswith("tax_gap"):
        return out / f"{name}.json"
    return out / f"{name}.csv" if name == "life_insurance_bequest" else out / name


def run_step(out: Path, name: str, script: str, args: list[str]) -> dict:
    cmd = [sys.executable, str(EXAMPLES / script), *args]
    if name in OUT_FLAG:
        cmd += [OUT_FLAG[name], str(target(out, name))]
    env = {**os.environ, "MPLBACKEND": "Agg"}
    t0 = time.time()
    with open(out / f"{name}.log", "w", encoding="utf-8") as log:
        code = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, env=env, check=False).returncode
    seconds = round(time.time() - t0, 1)
    print(f"{'OK  ' if code == 0 else 'ÉCHEC'} {name} ({seconds} s)" + ("" if code == 0 else
          f" : voir {out / f'{name}.log'}"), flush=True)
    return {"command": [Path(c).name if c.endswith(".py") else c for c in cmd[1:]],
            "exit_code": code, "seconds": seconds}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    parser.add_argument("--out", type=Path, default=Path("outputs/paper"))
    parser.add_argument("--quick", action="store_true", help="petits échantillons : vérifie que tout tourne")
    parser.add_argument("--only", nargs="+", choices=[s[0] for s in STEPS], help="n'exécuter que ces étapes")
    parser.add_argument("--compare", type=Path, help="dossier d'une exécution précédente")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    steps = {}
    for name, script, full, quick in STEPS:
        if args.only and name not in args.only:
            continue
        steps[name] = run_step(args.out, name, script, quick if args.quick else full)

    files = {str(p.relative_to(args.out)): sha256(p) for p in sorted(args.out.rglob("*"))
             if p.is_file() and p.name != "manifest.json"}
    manifest = {"commit": git_commit(), "date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "python": sys.version.split()[0], "quick": args.quick, "steps": steps, "files": files}
    (args.out / "manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8")

    if args.compare:
        old = json.loads((args.compare / "manifest.json").read_text(encoding="utf-8"))
        changed = sorted(f for f in files if f in old["files"] and old["files"][f] != files[f]
                         and not f.endswith(".log"))
        new = sorted(f for f in files if f not in old["files"])
        print(f"\nPar rapport à {args.compare} (commit {old['commit'][:7]}) : "
              f"{len(changed)} fichier(s) modifié(s), {len(new)} nouveau(x).")
        for f in changed:
            print(f"  modifié : {f}")
        for f in new:
            print(f"  nouveau : {f}")

    failed = [n for n, s in steps.items() if s["exit_code"] != 0]
    if failed:
        sys.exit(f"Étape(s) en échec : {', '.join(failed)}. Lire le journal de chacune dans {args.out}/, "
                 "corriger le script ou le code appelé, puis relancer avec --only.")
    print(f"\nTous les résultats sont dans {args.out}/ (manifeste : manifest.json).")


if __name__ == "__main__":
    main()
