"""
Tables et macros LaTeX des sections 6 à 9 du manuscrit JEDC, lues dans les
résultats de la commande unique.

    python examples/paper_results.py --out outputs/paper
    python examples/paper_jedc_tables.py outputs/paper [--out outputs/paper/jedc]

Ce script ne calcule rien : il relit les journaux des étapes de
``paper_results.py`` (tableaux imprimés par pandas) et les fichiers JSON, et
les met en forme. Ainsi aucun chiffre du manuscrit n'est recopié à la main.
Si un script change la forme de ce qu'il imprime, la lecture échoue avec un
message qui nomme le tableau introuvable : c'est voulu.

Écrit ``numbers_jedc_fr.tex`` (macros) et ``tab_*.tex`` (tableaux).
"""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import pandas as pd

LABELS = {
    "agriculteur": "Agriculteurs", "artisan_commercant": "Artisans, commerçants",
    "profession_liberale": "Prof. libérales", "cadre": "Cadres",
    "profession_intermediaire": "Prof. intermédiaires", "employe": "Employés",
    "ouvrier": "Ouvriers",
    "retraite_autre_salarie": "Retraités, anciens autres salariés",
    "retraite_cadre": "Retraités, anciens cadres",
    "retraite_independant": "Retraités, anciens indépendants",
}
ACTIVE = ["agriculteur", "artisan_commercant", "profession_liberale", "cadre",
          "profession_intermediaire", "employe", "ouvrier"]
RETIRED = ["retraite_autre_salarie", "retraite_cadre", "retraite_independant"]


# ----------------------------------------------------------------------------
# Lecture des tableaux imprimés par pandas
# ----------------------------------------------------------------------------

def _number(token: str) -> float | str:
    try:
        return float(token.replace(",", ""))
    except ValueError:
        return token


def read_table(log: Path, title: str, following: int = 0) -> pd.DataFrame:
    """
    Tableau imprimé (``DataFrame.to_string``) qui suit la ligne commençant par
    ``title`` dans ``log`` ; avec ``following`` = k, le k-ième tableau imprimé
    après celui-là sans titre propre. Les colonnes sont séparées par deux
    espaces au moins ; un index à plusieurs niveaux, dont pandas n'imprime que
    les changements, est complété vers le bas.

    Raises:
        ValueError: titre absent ou tableau vide ; le message nomme le journal.
    """
    lines = log.read_text(encoding="utf-8").splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith(title)]
    if not starts:
        raise ValueError(f"Tableau « {title} » absent de {log} : le script a changé ce qu'il "
                         "imprime ; adaptez paper_jedc_tables.py.")
    i = starts[0] + 1
    for _ in range(following + 1):
        frame, i = _parse(lines, i, title, log)
    return frame


def _parse(lines: list[str], i: int, title: str, log: Path) -> tuple[pd.DataFrame, int]:
    """Un tableau à partir de la ligne ``i`` (lignes vides sautées) ; renvoie aussi la suite."""
    while i < len(lines) and not lines[i].strip():
        i += 1
    if i >= len(lines):
        raise ValueError(f"Tableau « {title} » absent de {log}.")
    header = lines[i]
    spans = [(m.start(), m.end(), m.group()) for m in re.finditer(r"\S+(?: \S+)*", header)]
    if header[:1].strip():  # nom de l'axe des colonnes imprimé en tête
        spans = spans[1:]
    columns = [name for _, _, name in spans]
    ends = [end for _, end, _ in spans]
    i += 1
    names: list[str] = []
    if i < len(lines) and lines[i].strip():
        tokens = lines[i].split()
        if all(isinstance(_number(t), str) for t in tokens) \
                and len(lines[i].rstrip()) <= spans[0][0]:
            names = tokens
            i += 1
    levels = max(len(names), 1)
    rows, index = [], []
    last = [""] * levels
    # Fin du tableau : ligne vide, ou phrase imprimée juste après (« ... : »).
    while i < len(lines) and lines[i].strip() and " : " not in lines[i] \
            and not lines[i].rstrip().endswith(":"):
        line = lines[i].ljust(ends[-1])
        # Colonnes alignées à droite sur la fin de leur en-tête ; la première
        # commence après l'étiquette de ligne (son dernier mot avant ends[0]).
        head = line[:ends[0]].rstrip()
        first = head.split()[-1] if head.split() else ""
        labels = head[: len(head) - len(first)].split()
        cells = [first] + [line[ends[j - 1]:ends[j]].strip() for j in range(1, len(ends))]
        if len(labels) > levels or len(labels) == 0 and levels == 1:
            raise ValueError(f"Ligne illisible dans « {title} » ({log}) : {lines[i]!r}")
        labels = last[: levels - len(labels)] + labels
        last = labels
        index.append(tuple(labels) if levels > 1 else labels[0])
        rows.append([_number(v) for v in cells])
        i += 1
    if not rows:
        raise ValueError(f"Tableau « {title} » vide dans {log}.")
    idx = pd.MultiIndex.from_tuples(index, names=names) if levels > 1 else pd.Index(index)
    return pd.DataFrame(rows, index=idx, columns=columns), i


def find(log: Path, pattern: str) -> re.Match[str]:
    match = re.search(pattern, log.read_text(encoding="utf-8"))
    if match is None:
        raise ValueError(f"Motif {pattern!r} absent de {log} : adaptez paper_jedc_tables.py.")
    return match


# ----------------------------------------------------------------------------
# Mise en forme française
# ----------------------------------------------------------------------------

def fr(x: float, digits: int = 1) -> str:
    """Nombre à la française : espace fine des milliers, virgule décimale."""
    sign = r"\ensuremath{-}" if x < 0 else ""
    text = f"{abs(x):,.{digits}f}".replace(",", " ").replace(".", "{,}")
    return sign + text.replace(" ", r"\,")


def pct(x: float, digits: int = 1) -> str:
    """Part (0,123) en pourcentage."""
    return fr(100 * x, digits) + r"\,\%"


def keur(x: float) -> str:
    return fr(x / 1000, 0)


def table(caption: str, label: str, spec: str, head: list[str], body: list[list[str]],
          note: str = "", resize: bool = False) -> str:
    lines = [r"\begin{table}[!htbp]\centering\footnotesize",
             rf"\caption{{{caption}}}\label{{{label}}}"]
    if resize:
        lines.append(r"\resizebox{\textwidth}{!}{%")
    lines += [rf"\begin{{tabular}}{{{spec}}}", r"\toprule", " & ".join(head) + r" \\",
              r"\midrule"]
    lines += [" & ".join(row) + r" \\" for row in body]
    lines += [r"\bottomrule", r"\end{tabular}" + ("}" if resize else "")]
    if note:
        lines.append(rf"\par\smallskip\parbox{{\textwidth}}{{\scriptsize {note}}}")
    lines += [r"\end{table}", ""]
    return "\n".join(lines)


# ----------------------------------------------------------------------------
# Sections
# ----------------------------------------------------------------------------

def validation(res: Path, macros: dict[str, str]) -> None:
    """§ 6 : retraités contre ERFS, IP1792 et COR ; perte d'une optimisation avant impôt."""
    log = res / "retirees.log"
    m = find(log, r"Niveau de vie moyen : ([\d,]+) € 2024 \(ERFS 2018 : ([\d,]+) € 2024\)")
    macros["RetLsSim"], macros["RetLsErfs"] = (fr(float(g.replace(",", "")), 0) for g in m.groups())
    m = find(log, r"Baisse au départ.*: (-?[\d.]+)% \(IP 1792.*femmes (-?[\d.]+)%, "
                  r"hommes (-?[\d.]+)%")
    macros["RetDropSim"], macros["RetDropF"], macros["RetDropM"] = (
        fr(float(g)) + r"\,\%" for g in m.groups())
    m = find(log, r"Pensions nettes seules / revenu d'actif : (-?[\d.]+)%")
    macros["RetDropPensionOnly"] = fr(float(m.group(1))) + r"\,\%"
    m = find(log, r"revenu < Q1 : ([\d,]+) € \(COR : ([\d,]+) € brut\) ; revenu > Q3 : ([\d,]+) € "
                  r"\(COR : ([\d,]+) € brut\)")
    q1, q1c, q3, q3c = (float(g.replace(",", "")) for g in m.groups())
    macros.update(RetWealthQOne=keur(q1), RetWealthQOneCor=keur(q1c),
                  RetWealthQThree=keur(q3), RetWealthQThreeCor=keur(q3c))
    m = find(log, r"Rendement courant du patrimoine : retraités ([\d.]+)%, actifs ([\d.]+)%")
    macros["CapYieldRet"], macros["CapYieldAct"] = (fr(float(g), 2) + r"\,\%" for g in m.groups())
    losses = []
    for mode in ("stochastic", "simple"):
        data = json.loads((res / f"tax_gap_{mode}.json").read_text(encoding="utf-8"))
        values = [v["ce_loss_bp"] for h in data["horizons"].values()
                  for v in h["by_lambda"].values()]
        losses.append((min(values), max(values)))
        if mode == "stochastic":
            macros["TaxGapScen"] = fr(data["n_scenarios"], 0)
            macros["TaxGapTmi"] = pct(data["household"]["marginal_rate"], 0)
    macros.update(TaxGapStochMin=fr(losses[0][0]), TaxGapStochMax=fr(losses[0][1]),
                  TaxGapSimpleMin=fr(losses[1][0]), TaxGapSimpleMax=fr(losses[1][1]))


def benchmark(res: Path, macros: dict[str, str], out: Path) -> None:
    """§ 7 : FinancYou, cycle de vie (avec et sans W ≥ 0) et règle fixe."""
    log = res / "benchmark_csp.log"
    rates = read_table(log, "Médianes par CSP")
    wealth = read_table(log, "Patrimoine médian (euros)")
    text = log.read_text(encoding="utf-8")
    block = text[text.index("Part des foyers CVc dont la contrainte mord"):].split("\n\n")[0]
    binds = [float(m) for m in re.findall(r"^\S+\s+([\d.]+)$", block, flags=re.M)]
    if len(binds) != len(ACTIVE):
        raise ValueError(f"Part des foyers CVc contraints illisible dans {log}.")
    neg = read_table(log, "Variante R : part des foyers à patrimoine négatif")
    body = []
    for c in ACTIVE:
        r, w = rates.loc[c], wealth.loc[c]
        body.append([LABELS[c], pct(r["taux_epargne_FY"], 0), pct(r["taux_epargne_CV"], 0),
                     pct(r["taux_epargne_CVc"], 0), keur(w["retraite_FY"]),
                     keur(w["retraite_CVc"]), keur(w["retraite_RF"]), keur(w["85ans_FY"]),
                     keur(w["85ans_FYR"]), keur(w["85ans_CVc"]), keur(w["85ans_RF"])])
    (out / "tab_benchmark_fr.tex").write_text(table(
        "Trois ménages sur les mêmes revenus, médianes par CSP de la personne de référence. "
        "Taux d'épargne de l'année~0 ; patrimoine accumulé depuis zéro, en k\\euro{} de 2024, "
        "au départ en retraite et à 85 ans. FY : FinancYou, dépenses proportionnelles aux "
        "revenus ; FY\\textsubscript{R} : dépenses de retraite calées sur le taux d'épargne des "
        "plus de 65~ans ; CV : cycle de vie sans contrainte d'emprunt ; CV\\textsubscript{c} : "
        "cycle de vie sous $W\\ge 0$ ; RF : règle fixe.",
        "tab:benchmark", "lrrrrrrrrrr",
        ["CSP", "FY", "CV", "CV\\textsubscript{c}", "FY", "CV\\textsubscript{c}", "RF", "FY",
             "FY\\textsubscript{R}", "CV\\textsubscript{c}", "RF"], body, resize=True),
        encoding="utf-8")
    cv_negative = [c for c in ACTIVE if wealth.loc[c, "85ans_CV"] < 0]
    macros["BenchCvNegCount"] = fr(len(cv_negative), 0)
    macros["BenchCvMinEightyFive"] = keur(min(wealth.loc[c, "85ans_CV"] for c in ACTIVE))
    macros["BenchBindsMin"] = pct(min(binds), 0)
    macros["BenchFyrNegMax"] = pct(float(neg["85 ans"].max()), 0)
    for c, key in (("cadre", "Cadre"), ("employe", "Employe"), ("ouvrier", "Ouvrier")):
        macros[f"BenchFyEightyFive{key}"] = keur(wealth.loc[c, "85ans_FY"])
        macros[f"BenchFyrEightyFive{key}"] = keur(wealth.loc[c, "85ans_FYR"])
        macros[f"BenchRfEightyFive{key}"] = keur(wealth.loc[c, "85ans_RF"])
        macros[f"BenchRateFy{key}"] = pct(rates.loc[c, "taux_epargne_FY"], 0)
        macros[f"BenchRateCvc{key}"] = pct(rates.loc[c, "taux_epargne_CVc"], 0)


def _ci(text: str) -> str:
    """« [a ; b] ns » → « [a ; b] » en français, ns conservé."""
    m = re.match(r"\[(-?[\d.]+) ; (-?[\d.]+)\]( ns)?", str(text))
    if m is None:
        raise ValueError(f"Intervalle illisible : {text!r}")
    return f"[{fr(float(m.group(1)), 0)} ; {fr(float(m.group(2)), 0)}]" + (
        r"\textsuperscript{ns}" if m.group(3) else "")


def reform(res: Path, macros: dict[str, str], out: Path) -> None:
    """§ 8 : plafond du PEA (étape reform) et abattement de l'AV (étape reform_av_scale)."""
    pea, av = res / "reform.log", res / "reform_av_scale.log"
    gain = read_table(pea, "Gain moyen d'équivalent certain")
    touched = read_table(pea, "Part des foyers touchés")
    by_csp = read_table(pea, "Par CSP (M€/an, total)")
    gain_av = read_table(av, "Gain moyen d'équivalent certain")
    by_csp_av = read_table(av, "Par CSP (M€/an, total)")
    pea_vars = ["pea_75k", "pea_300k", "pea_sans_plafond"]
    av_vars = ["av_abattement_0", "av_abattement_x0.5", "av_abattement_x2"]
    body = []
    for c in ACTIVE:
        body.append([LABELS[c]]
                    + [fr(gain.loc[c, v], 2) for v in pea_vars]
                    + [pct(touched.loc[c, "pea_75k"], 0)]
                    + [fr(gain_av.loc[c, v], 2) for v in av_vars])
    (out / "tab_reform_gain_fr.tex").write_text(table(
        "Gain moyen d'équivalent certain des agents, en points de base par an, par CSP. PEA : "
        "plafond de versement de 75\\,k\\euro, 300\\,k\\euro{} ou supprimé ; part des foyers "
        "dont le gain dépasse 0,1~pb en valeur absolue sous le plafond de 75\\,k\\euro. AV : "
        "abattement supprimé, divisé par deux ou doublé, l'assurance-vie évaluée au montant "
        "qu'elle reçoit et rachetée sur la durée de retraite du foyer.",
        "tab:reform_gain", "lrrrrrrr",
        ["CSP", "PEA 75k", "PEA 300k", "PEA $\\infty$", "touchés", "AV $\\times 0$",
         "AV $\\times 0{,}5$", "AV $\\times 2$"], body, resize=True), encoding="utf-8")
    costs = []
    for log, variants in ((pea, pea_vars), (av, av_vars)):
        text = log.read_text(encoding="utf-8")
        start = text.index("Coût annuel agrégé (M€")
        block = text[start:].split("\n\n")[0].splitlines()[2:]
        for line in block:
            m = re.match(r"(\S+)\s+(-?[\d.]+)\s+(\[[^\]]+\](?: ns)?)\s+(-?[\d.]+)\s+"
                         r"(\[[^\]]+\](?: ns)?)\s+(-?[\d.]+)\s+(\[[^\]]+\](?: ns)?)", line)
            if m is None or m.group(1) not in variants:
                continue
            costs.append([m.group(1)] + [m.group(k) for k in range(2, 8)])
    if len(costs) != len(pea_vars) + len(av_vars):
        raise ValueError("Coûts agrégés incomplets dans reform.log / reform_av_scale.log.")
    names = {"pea_75k": "PEA, plafond 75\\,k\\euro", "pea_300k": "PEA, plafond 300\\,k\\euro",
             "pea_sans_plafond": "PEA, sans plafond",
             "av_abattement_0": "AV, abattement $\\times 0$",
             "av_abattement_x0.5": "AV, abattement $\\times 0{,}5$",
             "av_abattement_x2": "AV, abattement $\\times 2$"}
    body = [[names[r[0]], fr(float(r[1]), 0), _ci(r[2]), fr(float(r[3]), 0), _ci(r[4]),
             fr(float(r[5]), 0), _ci(r[6])] for r in costs]
    (out / "tab_reform_cost_fr.tex").write_text(table(
        "Coût annuel pour l'État, en M\\euro{} (négatif : recette), agrégé avec le nombre de "
        "ménages de chaque CSP (recensement 2023), intervalle de confiance à 95\\,\\% par "
        "1\\,000 tirages bootstrap des foyers. Mécanique : allocation réformée, sous les "
        "règles de référence moins sous la réforme (perte de recette initiale) ; "
        "réallocation : allocation de référence moins allocation réformée, sous les règles "
        "de référence. ns : intervalle contenant zéro.",
        "tab:reform_cost", "lrrrrrr",
        ["Réforme", "Total", "IC 95\\,\\%", "Mécanique", "IC 95\\,\\%", "Réallocation",
         "IC 95\\,\\%"], body, resize=True), encoding="utf-8")
    cost = {r[0]: float(r[1]) for r in costs}
    meca = {r[0]: float(r[3]) for r in costs}
    realloc = {r[0]: float(r[5]) for r in costs}
    macros.update(ReformPeaNoCapMeca=fr(meca["pea_sans_plafond"], 0),
                  ReformPeaNoCapRealloc=fr(realloc["pea_sans_plafond"], 0),
                  ReformAvTwoMeca=fr(meca["av_abattement_x2"], 0),
                  ReformAvTwoRealloc=fr(realloc["av_abattement_x2"], 0),
                  ReformAvZeroMeca=fr(meca["av_abattement_0"], 0),
                  ReformAvZeroRealloc=fr(realloc["av_abattement_0"], 0))
    macros["ReformPeaSeventyFiveLossMax"] = fr(float(-gain["pea_75k"].min()), 2)
    macros["ReformAvZeroLossMax"] = fr(float(-gain_av["av_abattement_0"].min()), 2)
    manifest = json.loads((res / "manifest.json").read_text(encoding="utf-8"))
    for step, name in (("reform", "ReformPeaN"), ("reform_av_scale", "ReformAvN")):
        if step not in manifest.get("steps", {}):
            raise ValueError(f"{res / 'manifest.json'} ne contient pas l'étape {step} : "
                             "fusionnez les manifestes des exécutions partielles.")
        command = manifest["steps"][step]["command"]
        macros[name] = fr(float(command[command.index("--n") + 1]), 0)
    macros.update(ReformPeaSeventyFiveCost=fr(cost["pea_75k"], 0),
                  ReformPeaNoCapCost=fr(cost["pea_sans_plafond"], 0),
                  ReformAvTwoCost=fr(cost["av_abattement_x2"], 0),
                  ReformAvZeroCost=fr(cost["av_abattement_0"], 0))
    macros["ReformGainMax"] = fr(float(max(gain[pea_vars].abs().max().max(),
                                           gain_av[av_vars].abs().max().max())), 2)
    macros["ReformTouchedMax"] = pct(float(touched["pea_75k"].max()), 0)
    macros["ReformPeaSeventyFiveCadres"] = fr(by_csp.loc["cadre", "pea_75k"], 0)
    macros["ReformAvTwoCadres"] = fr(by_csp_av.loc["cadre", "av_abattement_x2"], 0)
    m = find(pea, r"Correction de martingale rates : facteur ([\d.]+)")
    macros["MartCorrection"] = pct(float(m.group(1)) - 1)


def gse_checks(res: Path, macros: dict[str, str]) -> None:
    """Biais brut corrigé du générateur et sensibilités de ρ et de σ Hull-White.

    gse.log contient deux corrections : la première pour le tableau des séries
    (--scenarios), la seconde pour le test de martingale (--martingale-scenarios).
    """
    factors = re.findall(r"Correction de martingale rates : facteur ([\d.]+)",
                         (res / "gse.log").read_text(encoding="utf-8"))
    if len(factors) != 2:
        raise ValueError(f"{res / 'gse.log'} : 2 corrections de martingale attendues, "
                         f"{len(factors)} trouvées ; relancer paper_results.py --only gse.")
    macros["MartBiasTable"] = pct(float(factors[0]) - 1)
    macros["MartBiasTest"] = pct(float(factors[1]) - 1)
    rho = find(res / "sensitivity_rho.log",
               r"\+0\.039000\s+immobilier : ([-+\d.]+), ([-+\d.]+), ([-+\d.]+)")
    macros["RhoReThirty"] = fr(float(rho.group(3)), 1)
    hw = res / "sensitivity_hw_sigma.log"
    down = find(hw, r"\+0\.003422\s+actions : ([-+\d.]+), ([-+\d.]+), ([-+\d.]+)")
    up = find(hw, r"\+0\.010266\s+actions : ([-+\d.]+), ([-+\d.]+), ([-+\d.]+)")
    macros["HwSigmaEqDown"] = fr(float(down.group(3)), 0)
    macros["HwSigmaEqUp"] = fr(float(up.group(3)), 0)


def life_insurance(res: Path, macros: dict[str, str], out: Path) -> None:
    """Part de l'AV dans l'optimum, avec et sans valeur de transmission (§ 3 et § 8)."""
    log = res / "life_insurance_bequest.log"
    for key, pattern in (("AvShareRef", r"\(av_ref\) : ([\d.]+)%"),
                         ("AvShareBequest", r"\(av_bequest\) : ([\d.]+)%"),
                         ("AvObsTwentyFour", r"Observé 2024 \(collecte[^:]*: ([\d.]+)%"),
                         ("AvObsTwentyFive", r"Observé 2025 \(collecte[^:]*: ([\d.]+)%"),
                         ("AvUcShare", r"Part des UC dans les versements d'AV[^:]*: ([\d.]+)%"),
                         ("AvUcObs", r"Observé 2025 \(UC[^:]*: ([\d.]+)%")):
        macros[key] = fr(float(find(log, pattern).group(1))) + r"\,\%"
    t = read_table(log, "Assurance-vie par CSP")
    body = [[LABELS[c], pct(t.loc[c, "part_AV_ref"], 0), pct(t.loc[c, "part_AV_transmission"], 0),
             pct(t.loc[c, "detient_AV_transmission"], 0), pct(t.loc[c, "detention_Insee_2021"], 0)]
            for c in ACTIVE]
    (out / "tab_av_fr.tex").write_text(table(
        "Assurance-vie dans l'optimum des agents, par CSP : part moyenne de l'allocation sans et "
        "avec la valeur de transmission (rachat et legs pondérés par la mortalité de la CSP), part "
        "des foyers qui en détiennent (plus de 0,5\\,\\% de l'allocation) et détention observée "
        "\\citep[figure 1]{insee_ip1899}.",
        "tab:av", "lrrrr",
        ["CSP", "Part, rachat", "Part, transmission", "Détention", "Détention Insee 2021"],
        body, resize=True), encoding="utf-8")


def bequests(res: Path, macros: dict[str, str], out: Path) -> None:
    """§ 9 : successions, écart à l'Insee, héritiers."""
    log, log5 = res / "bequests.log", res / "bequests_ehpad5.log"
    summary = read_table(log, "Successions des foyers retraités")
    central = summary.xs("spouse_takes_all", level="rule")
    shares = read_table(log, "Part d'enfant par transmission")
    levers = read_table(log, "Contribution de chaque levier")
    levers5 = read_table(log5, "Contribution de chaque levier")
    heirs = read_table(log, "Patrimoine des enfants après la dernière succession")
    heirs_parent = read_table(log, "Patrimoine des enfants après la dernière succession",
                              following=1)
    body = []
    for c in RETIRED:
        lo, hi = central.loc[(c, "before_limit")], central.loc[(c, "after_limit")]
        body.append([LABELS[c], fr(lo["foyers"], 0), fr(lo["enfants_moyen"], 2),
                     fr(lo["dernier_deces_median"], 0), keur(lo["transmis_median"]),
                     keur(lo["transmis_moyen"]), pct(lo["part_payant_droits"], 0),
                     f"{pct(lo['taux_droits_agrege'])} -- {pct(hi['taux_droits_agrege'])}",
                     pct(shares.loc[c, "100k_plus"] / 100, 0)])
    (out / "tab_bequests_fr.tex").write_text(table(
        "Successions des couples de retraités avec enfants, cas central (le conjoint "
        "survivant garde tout ; donations et Ehpad des deux conjoints), euros 2024 "
        "constants. Transmis : succession et assurance-vie. Taux de droits agrégé : "
        "droits de succession et de "
        "donation rapportés au transmis, des primes d'AV toutes versées avant 70~ans à toutes "
        "après. Dernière colonne : part des parts d'enfant de 100\\,k\\euro{} ou plus.",
        "tab:bequests", "lrrrrrrrr",
        ["CSP du défunt", "Foyers", "Enfants", "Âge dernier décès", "Transmis méd. (k\\euro)",
         "Transmis moy. (k\\euro)", "Payent des droits", "Taux de droits", "Parts $\\ge$100k"],
        body, resize=True), encoding="utf-8")
    weighted = levers.loc[:, "ensemble_pondere"]
    insee = shares.loc[["insee_father", "insee_mother", "insee_both_parents"], "100k_plus"]
    macros.update(
        BqShareBase=fr(weighted["base"]) + r"\,\%", BqShareAll=fr(weighted["tous"]) + r"\,\%",
        BqShareDonations=fr(weighted["donations"]) + r"\,\%",
        BqShareEhpad=fr(weighted["ehpad_couple"]) + r"\,\%",
        BqShareEhpadFive=fr(levers5.loc["tous", "ensemble_pondere"]) + r"\,\%",
        BqInseeMin=fr(float(insee.min())) + r"\,\%", BqInseeMax=fr(float(insee.max())) + r"\,\%")
    rate = {c: (central.loc[(c, "before_limit"), "taux_droits_agrege"],
                central.loc[(c, "after_limit"), "taux_droits_agrege"]) for c in RETIRED}
    macros["BqRateOtherLo"], macros["BqRateOtherHi"] = (pct(x) for x in rate[RETIRED[0]])
    macros["BqRateCadreLo"], macros["BqRateCadreHi"] = (pct(x) for x in rate[RETIRED[1]])
    macros["BqPayOther"] = pct(central.loc[(RETIRED[0], "before_limit"), "part_payant_droits"], 0)
    macros["BqPayCadre"] = pct(central.loc[(RETIRED[1], "before_limit"), "part_payant_droits"], 0)
    hp = heirs_parent
    body = [[LABELS[c], fr(hp.loc[c, "enfants"], 0), keur(hp.loc[c, "tire_median"]),
             keur(hp.loc[c, "recu_median"]), keur(hp.loc[c, "recu_moyen"]),
             f"{pct(hp.loc[c, 'part_heritee_none'], 0)} -- "
             f"{pct(hp.loc[c, 'part_heritee_non_heirs'], 0)}"] for c in RETIRED]
    (out / "tab_heirs_fr.tex").write_text(table(
        "Patrimoine des enfants après la dernière succession de leurs parents, par CSP du "
        "parent, cas central, k\\euro{} de 2024. Tiré : patrimoine de la CSP de l'enfant (de "
        "retraité s'il a passé l'âge légal). Reçu : donation et successions nettes de droits. "
        "Part héritée : reçu sur patrimoine après héritage, entre les deux bornes du double "
        "compte (patrimoine tiré tel quel ; patrimoine tiré multiplié par le rapport du "
        "patrimoine des non-héritiers à celui de l'ensemble, Insee 2021).",
        "tab:heirs", "lrrrrr",
        ["CSP du parent", "Enfants", "Tiré méd.", "Reçu méd.", "Reçu moy.", "Part héritée"],
        body, resize=True), encoding="utf-8")
    macros["HeirChildren"] = fr(float(heirs["enfants"].sum()), 0)
    retired_law = [law for law in heirs.index if str(law).startswith("retraite_")]
    macros["HeirRetiredShare"] = pct(float(heirs.loc[retired_law, "enfants"].sum()
                                           / heirs["enfants"].sum()), 0)
    households = central.xs("before_limit", level="premiums")["foyers"]
    macros["BqHouseholds"] = fr(float(households.sum()), 0)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("results", type=Path, help="dossier écrit par paper_results.py")
    parser.add_argument("--out", type=Path, default=None, help="défaut : RESULTS/jedc")
    args = parser.parse_args()
    out = args.out or args.results / "jedc"
    out.mkdir(parents=True, exist_ok=True)
    macros: dict[str, str] = {}
    validation(args.results, macros)
    gse_checks(args.results, macros)
    benchmark(args.results, macros, out)
    reform(args.results, macros, out)
    life_insurance(args.results, macros, out)
    bequests(args.results, macros, out)
    manifest = json.loads((args.results / "manifest.json").read_text(encoding="utf-8"))
    macros["JedcCommit"] = manifest["commit"][:7]
    lines = ["% Écrit par examples/paper_jedc_tables.py : ne pas modifier à la main."]
    lines += [rf"\newcommand{{\{k}}}{{{v}}}" for k, v in macros.items()]
    (out / "numbers_jedc_fr.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(macros)} macros et {len(list(out.glob('tab_*.tex')))} tableaux écrits dans {out}/")


if __name__ == "__main__":
    main()
