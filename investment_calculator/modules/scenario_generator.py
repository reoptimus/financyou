"""
Module 1: Economic Scenario Generator (GSE)

This module generates Monte Carlo economic scenarios for all asset classes.

INPUT STRUCTURE:
{
    'num_scenarios': int,           # Number of Monte Carlo scenarios (e.g., 1000)
    'time_horizon': int,            # Years to simulate (e.g., 30)
    'timestep': float,              # Time step in years (e.g., 1/12 for monthly, 1 for annual)
    'use_stochastic': bool,         # Use advanced ESG models vs simple
    'calibration_date': str,        # Date for EIOPA curve calibration (YYYY-MM-DD)
    'currency': str,                # Currency for calibration (e.g., 'EUR', 'USD')
    'correlation_matrix': dict,     # Cross-asset correlations (optional)
    'filter_explosive_rates': bool, # Stochastique : retirer les taux hors bornes (défaut False)
    'martingale_correction': bool,  # Stochastique : correction de martingale (défaut True)
    'economic_params': {
        'mean_reversion_speed': float,    # Hull-White parameter
        'volatility': float,              # Interest rate volatility
        'equity_drift': float,            # Equity expected return
        'equity_volatility': float,       # Equity volatility
        'real_estate_drift': float,       # Real estate expected return
        'real_estate_volatility': float,  # Real estate volatility
        'inflation_mean': float,          # Long-term inflation target
        'inflation_volatility': float,    # Inflation volatility
        'bond_return_mean': float,        # Bond expected return
        'bond_return_std': float          # Bond volatility
    }
}

Toute valeur absente de 'economic_params' est complétée par
investment_calculator.market_assumptions (étape 1.B.4), pas par un littéral
codé en dur : voir ScenarioGenerator.__init__. equity_drift et
real_estate_drift par défaut valent risk_free_proxy.mean + la prime de
risque monde réel correspondante (voir docs/validation/1b-hypotheses-monde-reel.md) ;
un economic_params['equity_drift'] fourni explicitement reste prioritaire.

OUTPUT STRUCTURE:
{
    'scenarios': pd.DataFrame,      # Shape: (num_scenarios * time_steps, n_columns)
                                   # Columns: ['scenario_id', 'time_period',
                                   #          'interest_rate', 'stock_return',
                                   #          'bond_return', 'real_estate_return',
                                   #          'inflation', 'house_price_return',
                                   #          'long_rate_10y']

    'deflators': pd.DataFrame,     # Risk-neutral deflators for pricing
                                   # Shape: (num_scenarios, time_steps)

    'metadata': {
        'generation_timestamp': datetime,
        'calibration_info': dict,
        'model_versions': dict,
        'random_seed': int
    },

    'diagnostics': {
        'mean_returns': dict,       # Average returns per asset class
        'volatilities': dict,       # Volatilities per asset class
        'correlations': pd.DataFrame, # Realized correlations
        'martingale_test': dict     # Martingale property tests (if stochastic)
    }
}
"""

import logging
import threading
import time
import warnings
from datetime import datetime

import numpy as np
import pandas as pd

from investment_calculator.market_assumptions import load_market_assumptions
from investment_calculator.modules.house_prices import (
    HOUSE_PRICE_SEED_OFFSET,
    house_price_returns,
)

# Import from existing modules
from investment_calculator.stochastic_models import (
    BlackScholesEquity,
    CorrelatedRandomGenerator,
    EIOPACalibrator,
    HullWhiteModel,
    RealEstateModel,
)

# Journalisation : logger nommé d'après le module, il hérite donc de la
# configuration posée par investment_calculator.logging_config.configure_logging().
logger = logging.getLogger(__name__)

# Les tirages passent par le générateur global de numpy : deux générations
# simultanées dans un même programme s'y mélangeraient, malgré la graine.
_GENERATION_LOCK = threading.Lock()

# Seuil du test de martingale, en erreurs types Monte-Carlo, au pire point de
# la grille. Quatre erreurs types laissent passer le bruit d'échantillonnage
# sur une trentaine de dates corrélées, pas un biais de quelques pour cent.
MARTINGALE_MAX_STANDARD_ERRORS = 4.0
# Facteurs du chemin stochastique, dans l'ordre de la matrice des chocs : les
# résidus Hull-White occupent la première place.
SHOCK_FACTORS = ['short_rate', 'inflation', 'real_estate', 'equity', 'real_estate_rate']
# Écart relatif en deçà duquel un écart, même significatif, est jugé sans
# portée : 0,5 % d'un prix. Au pas annuel, la discrétisation des taux laisse
# un biais de cet ordre à 30 ans, que l'erreur type devient assez fine pour
# détecter au-delà de 10 000 scénarios.
MARTINGALE_IMMATERIAL_DEVIATION = 0.005
# Maturité du taux long publié (colonne long_rate_10y), en années : celle de la
# prime de terme des hypothèses de marché (risk_premia.term, zéro-coupon 10 ans)
# et celle du renouvellement des obligations du fonds en euros (catalogue).
LONG_RATE_MATURITY_YEARS = 10


class ScenarioGenerator:
    """
    Economic Scenario Generator (GSE) - Module 1

    Generates comprehensive multi-asset economic scenarios using either:
    - Simple method: Correlated normal distributions
    - Advanced method: Stochastic models (Hull-White, Black-Scholes, etc.)

    Example:
        >>> config = {
        ...     'num_scenarios': 1000,
        ...     'time_horizon': 30,
        ...     'timestep': 1.0,
        ...     'use_stochastic': True,
        ...     'currency': 'EUR'
        ... }
        >>> generator = ScenarioGenerator()
        >>> results = generator.generate(config)
        >>> scenarios_df = results['scenarios']
    """

    def __init__(self, random_seed: int | None = None):
        """
        Initialize the Scenario Generator.

        Args:
            random_seed: Random seed for reproducibility
        """
        self.random_seed = random_seed
        if random_seed is not None:
            np.random.seed(random_seed)

        # Valeurs par défaut : données d'entrée versionnées (étape 1.B.4), plus
        # des littéraux codés en dur. Avant cette étape, equity_drift (0.10) et
        # real_estate_drift (0.08) étaient des constantes indépendantes du taux
        # sans risque ; elles sont désormais dérivées (taux sans risque + prime
        # de risque monde réel), pour rester cohérentes avec la séparation
        # risque-neutre/monde réel introduite à l'étape 1.B.3 même sur le
        # chemin de génération simple (qui n'a ni courbe EIOPA ni Hull-White).
        # Voir MarketAssumptions.equity_expected_return et
        # docs/journal-1b-calibration.md pour le détail. mean_reversion_speed
        # et hw_volatility restent un PLACEHOLDER non calibré (voir
        # rates.hull_white.status) tant que l'étape 1.B.5 n'est pas menée.
        assumptions = load_market_assumptions()
        self._market_assumptions_id = assumptions.id
        self.default_params = {
            'inflation_mean': assumptions.inflation_mean,
            'inflation_volatility': assumptions.inflation_volatility,
            'interest_mean': assumptions.risk_free_rate_mean,
            'interest_volatility': assumptions.risk_free_rate_volatility,
            'equity_drift': assumptions.equity_expected_return,
            'equity_volatility': assumptions.equity_volatility,
            'bond_return_mean': assumptions.bond_return_mean,
            'bond_return_std': assumptions.bond_return_volatility,
            'real_estate_drift': assumptions.real_estate_expected_return,
            'real_estate_volatility': assumptions.real_estate_volatility,
            # Advanced model parameters
            'mean_reversion_speed': assumptions.hull_white_mean_reversion_speed,
            'hw_volatility': assumptions.hull_white_volatility,
            'equity_dividend_yield': assumptions.dividend_yield,
            're_mean_reversion': assumptions.real_estate_mean_reversion,
            're_instantaneous_volatility': assumptions.real_estate_instantaneous_volatility,
            're_rate_correlation': assumptions.real_estate_rate_correlation,
            're_rental_yield': assumptions.real_estate_rental_yield,
            're_inflation_adj': assumptions.real_estate_inflation_adjustment,
            # Prix d'un logement détenu, distinct du rendement total immobilier.
            'house_price_real_trend': assumptions.house_price_real_trend,
            'house_price_deviation_volatility': assumptions.house_price_deviation_volatility,
            'house_price_mean_reversion': assumptions.house_price_mean_reversion,
            'term_premium_10y': assumptions.term_premium_10y,
        }

        # Défaut versionné (étape 1.B.4). Note : à l'écriture, aucun des deux
        # chemins de génération ne consomme validated['correlation_matrix']
        # (_generate_stochastic construit sa propre corrélation via
        # CorrelatedRandomGenerator, qui l'ignore) — voir known_gaps de
        # market_assumptions/default-2026.json et docs/journal-1b-calibration.md.
        self.default_correlations = assumptions.correlations

    def generate(self, config: dict) -> dict:
        """
        Generate economic scenarios based on configuration.

        Args:
            config: Configuration dictionary (see module docstring for structure)

        Returns:
            Dictionary with scenarios, deflators, metadata, and diagnostics
        """
        # Chronomètre pour tracer la durée de génération.
        start_time = time.perf_counter()

        # Validate and merge config with defaults
        validated_config = self._validate_config(config)

        n_scenarios = validated_config['num_scenarios']
        method = 'stochastique' if validated_config['use_stochastic'] else 'simple'
        logger.info(
            "Début de la génération de scénarios : %s scénarios, horizon %s ans, méthode %s",
            n_scenarios,
            validated_config['time_horizon'],
            method,
        )

        # Choose generation method
        scenario = validated_config['macro_scenario']
        if scenario is not None and not validated_config['use_stochastic']:
            raise ValueError(
                "Un scénario macro décale les chocs corrélés du GSE stochastique : "
                "passez use_stochastic=True."
            )
        if (scenario is not None and validated_config['martingale_correction']
                and validated_config['martingale_reference'] is None):
            # La correction de martingale recentrerait le scénario sur le
            # risque-neutre : on lui impose les facteurs du tirage central, de
            # même graine, qui ne retirent que le bruit d'échantillonnage.
            if self.random_seed is None:
                raise ValueError(
                    "Un scénario macro se compare au central sur les mêmes tirages : "
                    "donnez une graine (ScenarioGenerator(random_seed=...))."
                )
            central = ScenarioGenerator(random_seed=self.random_seed).generate(
                {**config, 'macro_scenario': None}
            )
            validated_config['martingale_reference'] = (
                central['diagnostics']['martingale_correction']['log_adjustments']
            )
            np.random.seed(self.random_seed)

        if validated_config['use_stochastic']:
            results = self._generate_stochastic(validated_config)
        else:
            results = self._generate_simple(validated_config)

        logger.info(
            "Fin de la génération de scénarios : %s scénarios produits en %.3f s (méthode %s)",
            n_scenarios,
            time.perf_counter() - start_time,
            method,
        )

        return results

    def _add_house_price_returns(
        self, scenarios_df: pd.DataFrame, n_scenarios: int, n_steps: int,
        timestep: float, params: dict, shocks: np.ndarray | None = None,
    ) -> None:
        """
        Ajoute la colonne ``house_price_return`` : rendement nominal du prix d'un
        logement détenu (:mod:`~investment_calculator.modules.house_prices`).

        Les chocs viennent d'un générateur à part, de graine dérivée de
        ``random_seed`` : les autres séries gardent exactement leurs tirages.
        Chemin stochastique : ``shocks`` est le choc immobilier du GSE (le
        facteur real_estate est estimé sur l'indice Insee des logements
        anciens) ; l'écart réel du prix suit alors les corrélations des chocs
        et les scénarios macro.
        """
        seed = None if self.random_seed is None else self.random_seed + HOUSE_PRICE_SEED_OFFSET
        inflation = scenarios_df['inflation'].to_numpy().reshape(n_scenarios, n_steps)
        returns = house_price_returns(
            inflation,
            real_trend=params['house_price_real_trend'],
            deviation_volatility=params['house_price_deviation_volatility'],
            mean_reversion=params['house_price_mean_reversion'],
            timestep=timestep,
            rng=None if shocks is not None else np.random.default_rng(seed),
            shocks=shocks,
        )
        scenarios_df['house_price_return'] = returns.reshape(-1)

    def _validate_config(self, config: dict) -> dict:
        """
        Validate and complete configuration with defaults.

        Args:
            config: User-provided configuration

        Returns:
            Complete validated configuration
        """
        # Required fields
        required = ['num_scenarios', 'time_horizon', 'timestep']
        for field in required:
            if field not in config:
                raise ValueError(f"Missing required field: {field}")

        # Set defaults for optional fields
        validated = {
            'num_scenarios': int(config['num_scenarios']),
            'time_horizon': int(config['time_horizon']),
            'timestep': float(config['timestep']),
            'use_stochastic': config.get('use_stochastic', False),
            'calibration_date': config.get('calibration_date', '2025-01-01'),
            'currency': config.get('currency', 'USD'),
            'yield_curve_id': config.get('yield_curve_id'),
            'correlation_matrix': config.get('correlation_matrix', {}),
            # Chemin stochastique : garder tous les chemins de taux (défaut),
            # ou retirer et régénérer ceux hors bornes. Le tri biaise la
            # mesure risque-neutre (zéro-coupon à 30 ans surévalué de 14 % au
            # pas annuel) : il n'est plus appliqué par défaut. Voir
            # HullWhiteModel.generate_scenarios(filter_explosive=...).
            'filter_explosive_rates': bool(config.get('filter_explosive_rates', False)),
            # Chemin stochastique : correction de martingale des indices
            # actions et immobilier (défaut), qui retire le bruit
            # d'échantillonnage de leur valeur déflatée moyenne. Voir
            # ScenarioGenerator._martingale_adjustment.
            'martingale_correction': bool(config.get('martingale_correction', True)),
            # Scénario macro (chantier GSE, phase C) : MacroScenario ou None.
            'macro_scenario': config.get('macro_scenario'),
            # Facteurs de la correction de martingale imposés (ceux du tirage
            # central), pour qu'un scénario macro ne soit pas recentré.
            'martingale_reference': config.get('martingale_reference'),
            'economic_params': {}
        }

        # Merge economic parameters with defaults
        user_params = config.get('economic_params', {})
        validated['economic_params'] = {**self.default_params, **user_params}

        # Merge correlations with defaults
        validated['correlation_matrix'] = {
            **self.default_correlations,
            **validated['correlation_matrix'],
        }

        return validated

    def _generate_simple(self, config: dict) -> dict:
        """
        Generate scenarios using simple correlated normal distributions.

        This is faster and simpler but less realistic than stochastic models.

        Args:
            config: Validated configuration

        Returns:
            Results dictionary
        """
        n_scenarios = config['num_scenarios']
        time_horizon = config['time_horizon']
        timestep = config['timestep']
        params = config['economic_params']

        n_steps = int(time_horizon / timestep)

        # Initialize arrays for all scenarios and time periods
        scenario_ids = []
        time_periods = []
        interest_rates = []
        stock_returns = []
        bond_returns = []
        real_estate_returns = []
        inflation_rates = []

        for scenario_idx in range(n_scenarios):
            scenario_id = f"scenario_{scenario_idx + 1:04d}"

            # Generate correlated shocks
            base_shock = np.random.randn(n_steps)
            inflation_shock = np.random.randn(n_steps)
            market_shock = np.random.randn(n_steps)

            # Generate time series for this scenario
            inflation = (
                params['inflation_mean'] +
                params['inflation_volatility'] * (0.7 * base_shock + 0.3 * inflation_shock)
            )

            interest = (
                params['interest_mean'] +
                params['interest_volatility'] * (0.5 * base_shock + 0.5 * inflation_shock)
            )

            stocks = (
                params['equity_drift'] +
                params['equity_volatility'] * (0.8 * market_shock + 0.2 * base_shock)
            )

            bonds = (
                params['bond_return_mean'] +
                params['bond_return_std'] * (-0.3 * market_shock + 0.7 * base_shock)
            )

            real_estate = (
                params['real_estate_drift'] +
                params['real_estate_volatility'] * (0.5 * market_shock + 0.5 * base_shock)
            )

            # Append to lists
            for step in range(n_steps):
                scenario_ids.append(scenario_id)
                time_periods.append((step + 1) * timestep)
                interest_rates.append(interest[step])
                stock_returns.append(stocks[step])
                bond_returns.append(bonds[step])
                real_estate_returns.append(real_estate[step])
                inflation_rates.append(inflation[step])

        # Create scenarios DataFrame
        scenarios_df = pd.DataFrame({
            'scenario_id': scenario_ids,
            'time_period': time_periods,
            'interest_rate': interest_rates,
            'stock_return': stock_returns,
            'bond_return': bond_returns,
            'real_estate_return': real_estate_returns,
            'inflation': inflation_rates,
        })
        self._add_house_price_returns(scenarios_df, n_scenarios, n_steps, timestep, params)
        # Mode simple, sans courbe : le taux long est le taux court de la
        # période plus la prime de terme 10 ans. Aucun tirage en plus, la suite
        # aléatoire est inchangée.
        scenarios_df['long_rate_10y'] = (
            scenarios_df['interest_rate'] + params.get('term_premium_10y', 0.0)
        )

        # Create deflators (simple discount factors)
        deflators_array = np.zeros((n_scenarios, n_steps))
        for i in range(n_scenarios):
            scenario_data = scenarios_df[scenarios_df['scenario_id'] == f"scenario_{i+1:04d}"]
            rates = scenario_data['interest_rate'].values
            deflators_array[i, :] = np.exp(-np.cumsum(rates * timestep))

        deflators_df = pd.DataFrame(
            deflators_array,
            columns=[f"t_{i+1}" for i in range(n_steps)]
        )
        deflators_df.insert(0, 'scenario_id', [f"scenario_{i+1:04d}" for i in range(n_scenarios)])

        # Calculate diagnostics
        diagnostics = self._calculate_diagnostics(scenarios_df, method='simple')

        # Metadata
        metadata = {
            'generation_timestamp': datetime.now(),
            'calibration_info': {
                'method': 'simple',
                'currency': config['currency'],
                'calibration_date': config['calibration_date'],
                # Les constantes par défaut de ce chemin (taux, primes de
                # risque, volatilités) sont une donnée d'entrée versionnée
                # depuis l'étape 1.B.4 : traçabilité au même titre que
                # yield_curve_id pour le chemin stochastique.
                'market_assumptions_id': self._market_assumptions_id,
            },
            'model_versions': {
                'gse': '2.0.0',
                'method': 'correlated_normal'
            },
            'random_seed': self.random_seed
        }

        return {
            'scenarios': scenarios_df,
            'deflators': deflators_df,
            'metadata': metadata,
            'diagnostics': diagnostics
        }

    def _generate_stochastic(self, config: dict) -> dict:
        """
        Generate scenarios using advanced stochastic models.

        This uses Hull-White for rates, Black-Scholes for equities, etc.
        More realistic but computationally intensive.

        Args:
            config: Validated configuration

        Returns:
            Results dictionary
        """
        n_scenarios = config['num_scenarios']
        T = config['time_horizon']
        dt = config['timestep']
        params = config['economic_params']

        n_steps = int(T / dt)
        # Les modèles indexent leurs sorties par date : la colonne i vaut t = i*dt,
        # et la colonne 0 (t = 0) ne porte aucun rendement (taux et rendements
        # nuls, déflateur égal à 1). Pour obtenir n_steps périodes, on simule
        # donc n_steps + 1 dates, et la colonne 0 est retirée à l'assemblage.
        n_dates = n_steps + 1
        # Les modèles recalculent leur nombre de dates par int(T / dt) : un
        # demi-pas de marge garantit qu'ils retrouvent n_dates malgré
        # l'arrondi flottant (avec dt = 1/12, int(25 * dt / dt) vaut 24).
        T_model = (n_dates + 0.5) * dt

        # Maturité du fonds obligataire, en pas : une hypothèse de marché
        # versionnée (bond.fund_maturity_years), pas un littéral du moteur.
        assumptions = load_market_assumptions()
        bond_maturity_steps = max(1, round(assumptions.bond_fund_maturity_years / dt))
        long_rate_steps = max(1, round(LONG_RATE_MATURITY_YEARS / dt))

        # Step 1: Load the yield curve — une donnée d'entrée versionnée (voir
        # investment_calculator.yield_curve), pas une formule dans le moteur.
        # Elle doit couvrir T plus la maturité du fonds obligataire, pour
        # valoriser en T l'obligation qu'il détient, et le taux long au début
        # de la dernière période.
        yield_curve_id, curve_vintage, f0t, P0t = self._load_yield_curve(
            config['yield_curve_id'], config['currency'], dt,
            n_dates + max(bond_maturity_steps, long_rate_steps),
        )

        # Step 2: Generate Hull-White interest rate scenarios
        hw_model = HullWhiteModel(
            a=params['mean_reversion_speed'],
            sigma=params['hw_volatility'],
            f0t=f0t,
            P0t=P0t,
            dt=dt,
            n_scenarios=n_scenarios,
            T=T_model
        )

        # Scénario macro : décalage des chocs indépendants, rangée 0 pour les
        # taux (Hull-White), les autres pour CorrelatedRandomGenerator.
        correlation = shock_correlation_matrix(params['re_rate_correlation'])
        macro = config['macro_scenario']
        independent_shift = (
            None if macro is None
            else macro.independent_shock_shift(
                np.linalg.cholesky(correlation), list(SHOCK_FACTORS), n_dates, dt
            )
        )
        hw_results = hw_model.generate_scenarios(
            filter_explosive=config['filter_explosive_rates'],
            shock_shift=None if independent_shift is None else independent_shift[0],
        )

        # Step 3: Generate correlated shocks
        corr_gen = CorrelatedRandomGenerator(
            correlation_matrix=correlation,
            asset_names=list(SHOCK_FACTORS),
            n_scenarios=n_scenarios,
            n_steps=n_dates,
            random_seed=self.random_seed
        )

        corr_results = corr_gen.generate(
            rate_residuals=hw_results['residuals'], mean_shift=independent_shift
        )

        # Deux univers, explicitement séparés (étape 1.B.3) : le monde réel
        # (taux sans risque + prime de risque) alimente les scénarios
        # projetés à l'utilisateur ; le risque-neutre (prime nulle) n'existe
        # que pour le test de martingalité, jamais pour une projection —
        # voir docs/validation/1b-hypotheses-monde-reel.md.

        # Step 4: Generate equity scenarios
        equity_model = BlackScholesEquity(
            sigma=params['equity_volatility'],
            dividend_yield=params['equity_dividend_yield'],
            dt=dt,
            n_scenarios=n_scenarios,
            T=T_model
        )

        equity_shocks = corr_gen.get_asset_shocks(corr_results['shocks'], 'equity')
        equity_results = equity_model.generate_returns(
            hw_results['Rt'],
            equity_shocks=equity_shocks,
            risk_premium=assumptions.equity_risk_premium,
        )
        # Même diffusion (equity_shocks), prime nulle : sert uniquement au
        # test de martingalité ci-dessous, jamais à une projection.
        equity_results_rn = equity_model.generate_returns(
            hw_results['Rt'],
            equity_shocks=equity_shocks,
            risk_premium=0.0,
        )

        # Step 5: Generate real estate scenarios
        re_model = RealEstateModel(
            a=params['re_mean_reversion'],
            sigma=params['re_instantaneous_volatility'],
            rental_yield=params['re_rental_yield'],
            inflation_adjustment=params['re_inflation_adj'],
            dt=dt,
            n_scenarios=n_scenarios,
            T=T_model
        )

        re_price_shocks = corr_gen.get_asset_shocks(corr_results['shocks'], 'real_estate')
        # Choc propre du processus auxiliaire r2, comme alea_r2 d'ImmoHW_V2.R.
        re_rental_shocks = corr_gen.get_asset_shocks(corr_results['shocks'], 'real_estate_rate')

        # Le drift d'ImmoHW_V2.R ne corrige ni la convexité ni la covariance
        # avec les taux ; celui-ci rend l'indice déflaté martingale, calculé
        # exactement à partir des sensibilités des deux modèles.
        re_drift = re_model.risk_neutral_drift(
            f0t,
            P0t,
            n_dates,
            hw_model.log_deflator_loadings(),
            corr_gen.shock_covariances(['short_rate', 'real_estate', 'real_estate_rate']),
        )

        re_results = re_model.generate_returns(
            hw_results['Rt'],
            f0t,
            re_price_shocks=re_price_shocks,
            re_rental_shocks=re_rental_shocks,
            risk_premium=assumptions.real_estate_risk_premium,
            drift=re_drift,
        )
        # Risque-neutre, mêmes chocs : sert au test de martingalité. Voir la
        # réserve sur sigma dans RealEstateModel.generate_returns.
        re_results_rn = re_model.generate_returns(
            hw_results['Rt'],
            f0t,
            re_price_shocks=re_price_shocks,
            re_rental_shocks=re_rental_shocks,
            risk_premium=0.0,
            drift=re_drift,
        )

        # Step 6: fonds obligataire à maturité constante, valorisé avec les prix
        # zéro-coupon Hull-White : rendements simples, coupon compris. Avant,
        # bond_return était le taux court, sans duration ni risque de taux.
        # Le coupon n'est pas encore publié : le CTO impose toujours la part
        # positive du rendement total comme revenu (net_returns._distributed_yield).
        # Monde réel : prime de terme (chantier GSE, PR B1) par un λ sur le
        # choc de taux, appliqué au seul fonds obligataire.
        rate_lambda = hw_model.rate_market_price_of_risk(assumptions.term_premium_10y)
        bond_returns, _ = hw_model.bond_fund_returns(
            hw_results['rt'], bond_maturity_steps, rate_market_price_of_risk=rate_lambda
        )
        # Taux long : zéro-coupon 10 ans au début de chaque période, auquel un
        # portefeuille obligataire en valeur comptable (fonds en euros)
        # réinvestit. Même convention que le fonds obligataire : les taux
        # courts ne sont pas décalés en monde réel, la prime de terme s'ajoute
        # aux titres longs. Pour un zéro-coupon de maturité 10 ans détenu à
        # l'échéance, l'excédent σλ·Σ B(τ) vaut, par construction de λ, la
        # prime de terme 10 ans.
        # Dates t_0 à t_{n-1} : la dernière date n'ouvre aucune période.
        long_rates = (
            hw_model.zero_coupon_yields(hw_results['rt'][:, :-1], long_rate_steps)
            + assumptions.term_premium_10y
        )

        # Step 7: Generate inflation (from correlated shocks)
        inflation_shocks = corr_gen.get_asset_shocks(corr_results['shocks'], 'inflation')
        inflation_rates = persistent_inflation(
            inflation_shocks,
            mean=params['inflation_mean'],
            stationary_volatility=params['inflation_volatility'],
            annual_persistence=assumptions.inflation_persistence,
            dt=dt,
        )

        # La croissance du PIB, fabriquée ici avec des poids 0,6 / 0,4 écrits en
        # dur et lue par aucun module, a été retirée (chantier GSE).

        # Step 8 bis: correction de martingale (chantier GSE, PR A4). Le test
        # de martingale porte sur le modèle BRUT, avant correction : c'est lui
        # qui dit si la dérive risque-neutre (RN-IMO, covariance comprise) est
        # juste. La correction ne retire ensuite que le bruit d'échantillonnage.
        raw_martingale = self._test_martingale(
            hw_results['deflators'],
            P0t,
            equity_index=np.exp(np.cumsum(equity_results_rn['total_returns'], axis=1)),
            real_estate_index=np.exp(np.cumsum(re_results_rn['total_returns'], axis=1)),
        )
        correction_info: dict = {'applied': bool(config['martingale_correction'])}
        if config['martingale_correction']:
            # Les taux d'abord : E[D(t)] recalé sur P(0, t) par un décalage
            # déterministe des taux de période. Sans cela, le bruit du
            # déflateur se reporterait sur le facteur des actifs risqués.
            reference = config['martingale_reference']
            raw_deflators = hw_results['deflators']
            n_cols = raw_deflators.shape[1]
            rate_log_factor = (
                np.log(np.asarray(P0t, dtype=float)[:n_cols]) - np.log(raw_deflators.mean(axis=0))
                if reference is None else np.asarray(reference['rates'])
            )
            log_adjustments: dict = {'rates': rate_log_factor}
            correction_info['log_adjustments'] = log_adjustments
            correction_info['reference_imposed'] = reference is not None
            hw_results['Rt'] = hw_results['Rt'] - np.diff(rate_log_factor, prepend=0.0)
            hw_results['deflators'] = raw_deflators * np.exp(rate_log_factor)
            correction_info['rates'] = {
                'max_factor_deviation': float(np.abs(np.expm1(rate_log_factor)).max()),
                'final_factor': float(np.exp(rate_log_factor[-1])),
                'final_standard_error': raw_martingale['rates']['final_standard_error'],
            }
            for name, rn_results, rw_results in (
                ('equity', equity_results_rn, equity_results),
                ('real_estate', re_results_rn, re_results),
            ):
                adjustment = (
                    self._martingale_adjustment(
                        hw_results['deflators'], rn_results['total_returns']
                    )
                    if reference is None else np.asarray(reference[name])
                )
                log_adjustments[name] = adjustment
                # Même facteur date par date pour l'univers risque-neutre et
                # le monde réel : la prime s'ajoute aux mêmes chocs, le bruit
                # d'échantillonnage est le même.
                for results in (rn_results, rw_results):
                    for key in ('total_returns', 'price_returns'):
                        if key in results:
                            results[key] = results[key] + adjustment
                factors = np.exp(np.cumsum(adjustment))
                standard_error = raw_martingale[name]['final_standard_error']
                correction_info[name] = {
                    'max_factor_deviation': float(np.abs(factors - 1.0).max()),
                    'final_factor': float(factors[-1]),
                    'final_standard_error': standard_error,
                }
            for name, info in correction_info.items():
                if not isinstance(info, dict) or name == 'log_adjustments':
                    continue
                # Un facteur loin de 1 en erreurs types ne corrige plus du bruit
                # mais un biais : le signaler plutôt que le masquer.
                deviation = abs(info['final_factor'] - 1.0)
                info['beyond_noise'] = bool(
                    deviation > MARTINGALE_IMMATERIAL_DEVIATION
                    and deviation > MARTINGALE_MAX_STANDARD_ERRORS * info['final_standard_error']
                )
                if info['beyond_noise']:
                    logger.warning(
                        "Correction de martingale %s : facteur %.4f à l'horizon, au-delà "
                        "du bruit d'échantillonnage (%.1f erreurs types). Le modèle brut est "
                        "biaisé : voir diagnostics['martingale_test'] avant d'utiliser ces "
                        "scénarios.",
                        name, info['final_factor'], deviation / info['final_standard_error'],
                    )

        # Step 9: Assemble into DataFrame
        # Les modèles produisent des rendements logarithmiques (taux continus
        # de période, log-rendements de l'indice). Les consommateurs des
        # scénarios (GSE+, mode simple) composent en (1 + r) : on publie donc
        # des rendements simples, r = exp(log r) - 1. Les déflateurs et le
        # test de martingalité restent calculés sur les sorties logarithmiques.
        period_rates = np.expm1(hw_results['Rt'])
        stock_simple = np.expm1(equity_results['total_returns'])
        bond_simple = bond_returns  # déjà des rendements simples (bond_fund_returns)
        long_rate_simple = np.expm1(long_rates)
        real_estate_simple = np.expm1(re_results['total_returns'])

        scenario_ids = []
        time_periods = []
        interest_rates_list = []
        stock_returns_list = []
        bond_returns_list = []
        real_estate_returns_list = []
        inflation_rates_list = []
        long_rates_list = []

        for scenario_idx in range(n_scenarios):
            scenario_id = f"scenario_{scenario_idx + 1:04d}"

            # La période k couvre ](k-1)*dt, k*dt] : c'est la colonne k des
            # modèles. La colonne 0 (t = 0) n'est pas une période.
            for step in range(1, n_dates):
                scenario_ids.append(scenario_id)
                time_periods.append(step * dt)
                interest_rates_list.append(period_rates[scenario_idx, step])
                stock_returns_list.append(stock_simple[scenario_idx, step])
                bond_returns_list.append(bond_simple[scenario_idx, step])
                real_estate_returns_list.append(real_estate_simple[scenario_idx, step])
                inflation_rates_list.append(inflation_rates[scenario_idx, step])
                # Taux connu au début de la période k : date t_{k-1}.
                long_rates_list.append(long_rate_simple[scenario_idx, step - 1])

        scenarios_df = pd.DataFrame({
            'scenario_id': scenario_ids,
            'time_period': time_periods,
            'interest_rate': interest_rates_list,
            'stock_return': stock_returns_list,
            'bond_return': bond_returns_list,
            'real_estate_return': real_estate_returns_list,
            'inflation': inflation_rates_list,
        })
        # Période k : colonne k du choc immobilier, comme l'inflation.
        self._add_house_price_returns(scenarios_df, n_scenarios, n_steps, dt, params,
                                      shocks=re_price_shocks[:, 1:])
        scenarios_df['long_rate_10y'] = long_rates_list

        # Create deflators DataFrame
        # Colonne t_k = D(k*dt), fin de la période k ; D(0) = 1 n'est pas repris.
        deflators_df = pd.DataFrame(
            hw_results['deflators'][:, 1:],
            columns=[f"t_{i+1}" for i in range(n_steps)]
        )
        deflators_df.insert(0, 'scenario_id', [f"scenario_{i+1:04d}" for i in range(n_scenarios)])

        # Calculate diagnostics
        diagnostics = self._calculate_diagnostics(scenarios_df, method='stochastic')

        # Indices de rendement total RISQUE-NEUTRES (dividendes/loyers
        # réinvestis, prime de risque nulle), normalisés à 1 en t=0, mêmes
        # conventions d'indexation que les déflateurs. Construits à partir de
        # equity_results_rn / re_results_rn, PAS des séries monde réel
        # utilisées dans scenarios_df : un indice qui inclut une prime de
        # risque n'a aucune raison d'être martingale une fois déflaté (voir
        # _test_martingale et docs/validation/1b-hypotheses-monde-reel.md).
        equity_index = np.exp(np.cumsum(equity_results_rn['total_returns'], axis=1))
        real_estate_index = np.exp(np.cumsum(re_results_rn['total_returns'], axis=1))

        # Modèle brut (avant correction) : voir l'étape 8 bis.
        diagnostics['martingale_test'] = raw_martingale
        # Après correction, les indices déflatés sont exacts par construction.
        diagnostics['martingale_test_corrected'] = self._test_martingale(
            hw_results['deflators'],
            P0t,
            equity_index=equity_index,
            real_estate_index=real_estate_index,
        )
        diagnostics['martingale_correction'] = correction_info

        # Metadata
        metadata = {
            'generation_timestamp': datetime.now(),
            'calibration_info': {
                'method': 'stochastic',
                'currency': config['currency'],
                'calibration_date': config['calibration_date'],
                # Le millésime de la courbe est une donnée d'entrée : une
                # simulation archivée doit pouvoir être rejouée en
                # référençant l'identifiant exact de la courbe utilisée
                # (voir investment_calculator.yield_curve).
                'yield_curve_id': yield_curve_id,
                'yield_curve_vintage_date': curve_vintage,
                'forward_curve_range': (float(f0t.min()), float(f0t.max())),
                # Chemins de taux sortis des bornes au tirage : retirés et
                # régénérés si le filtre est actif (ce qui tronque la
                # distribution), gardés sinon.
                'filter_explosive_rates': config['filter_explosive_rates'],
                'martingale_correction': config['martingale_correction'],
                'macro_scenario': (
                    None if config['macro_scenario'] is None else config['macro_scenario'].id
                ),
                'rate_paths_out_of_bounds': hw_results['n_out_of_bounds'],
                # Les rendements projetés (scenarios_df) sont monde réel :
                # taux sans risque + cette prime. Voir
                # docs/validation/1b-hypotheses-monde-reel.md.
                'market_assumptions_id': assumptions.id,
                # Provenance des paramètres Hull-White (surface de
                # swaptions et courbe de calibration), pour rejouer la
                # simulation ; voir rates.hull_white.calibration.
                'hull_white_status': assumptions.document['rates']['hull_white']['status'],
                'hull_white_calibration': assumptions.document['rates']['hull_white'].get(
                    'calibration'
                ),
                'equity_risk_premium': assumptions.equity_risk_premium,
                'real_estate_risk_premium': assumptions.real_estate_risk_premium,
                'term_premium_10y': assumptions.term_premium_10y,
                'rate_market_price_of_risk': rate_lambda,
            },
            'model_versions': {
                'gse': '2.0.0',
                'hull_white': '1.0.0',
                'black_scholes': '1.0.0',
                'real_estate': '1.0.0'
            },
            'random_seed': self.random_seed
        }

        # Entrées de valorisation (chantier GSE, PR B2) : un bien loué se
        # valorise scénario par scénario avec les taux Hull-White et l'indice
        # immobilier de rendement total (stochastic_models.leased_property).
        # Grille complète des modèles : colonne 0 = t = 0.
        valuation = {
            'hull_white': hw_model,
            'short_rates': hw_results['rt'],
            'deflators': hw_results['deflators'],
            'real_estate_log_returns': re_results['total_returns'],
            'real_estate_log_returns_rn': re_results_rn['total_returns'],
        }

        return {
            'scenarios': scenarios_df,
            'deflators': deflators_df,
            'metadata': metadata,
            'diagnostics': diagnostics,
            'valuation': valuation,
        }

    #: Courbe réelle par défaut, utilisée quand l'appelant n'en spécifie pas.
    #: Seule une courbe France/EUR est disponible aujourd'hui — voir
    #: investment_calculator/yield_curves/README.md. Un autre millésime ou
    #: un autre pays s'ajoute en déposant un nouveau fichier là-bas, jamais
    #: en modifiant cette constante pour pointer ailleurs en place.
    DEFAULT_YIELD_CURVE_ID = "eiopa-fr-2018-04"

    def _load_yield_curve(
        self,
        yield_curve_id: str | None,
        currency: str,
        dt: float,
        n_steps: int,
    ) -> tuple[str, str | None, np.ndarray, np.ndarray]:
        """
        Charger la courbe des taux à utiliser pour cette simulation.

        Priorité :
        1. ``yield_curve_id`` explicite (voir
           ``investment_calculator.yield_curve.list_yield_curves`` pour ce
           qui est disponible) — permet de fournir une courbe courante sans
           modifier le code, exactement comme un régime fiscal.
        2. La courbe réelle par défaut (France/EUR, avril 2018) si la devise
           demandée est EUR.
        3. À défaut d'une courbe réelle pour la devise demandée, la formule
           synthétique historique — un repli explicite et journalisé, pas
           un silence : voir ``_create_yield_curve``.

        Returns:
            Tuple ``(yield_curve_id, vintage_date, f0t, P0t)``.
            ``vintage_date`` vaut ``None`` pour la courbe synthétique : elle
            ne correspond à aucun millésime réel, ce serait mentir que de
            lui en inventer un.
        """
        from investment_calculator.yield_curve import load_yield_curve

        curve_id = yield_curve_id or (
            self.DEFAULT_YIELD_CURVE_ID if currency == 'EUR' else None
        )

        if curve_id is not None:
            curve = load_yield_curve(curve_id, dt=dt)
            return (
                curve.id,
                curve.vintage_date,
                curve.get_forward_curve(n_steps=n_steps),
                curve.get_bond_prices(n_steps=n_steps),
            )

        warnings.warn(
            f"Aucune courbe des taux réelle disponible pour la devise {currency!r} : "
            f"repli sur une courbe synthétique (formule paramétrique, aucun millésime "
            f"réel). Fournissez yield_curve_id pour utiliser une courbe réelle — voir "
            f"investment_calculator.yield_curve.list_yield_curves().",
            stacklevel=3,
        )
        spot_rates = self._create_yield_curve(currency)
        calibrator = EIOPACalibrator(spot_rates=spot_rates, dt=dt)
        calibrator.calibrate()
        return (
            "synthetic-nelson-siegel",
            None,
            calibrator.get_forward_curve(n_steps=n_steps),
            calibrator.get_bond_prices(n_steps=n_steps),
        )

    def _create_yield_curve(self, currency: str) -> np.ndarray:
        """
        Create synthetic yield curve for calibration.

        In production, this would load actual EIOPA curves from CSV files.

        Args:
            currency: Currency code

        Returns:
            Array of spot rates
        """
        # Synthetic yield curve (Nelson-Siegel parametric form)
        maturities = np.arange(1, 61)

        # Different curves per currency
        if currency == 'EUR':
            spot_rates = 0.015 + 0.020 * (1 - np.exp(-maturities / 10))
        elif currency == 'USD':
            spot_rates = 0.025 + 0.020 * (1 - np.exp(-maturities / 10))
        elif currency == 'GBP':
            spot_rates = 0.020 + 0.025 * (1 - np.exp(-maturities / 10))
        else:
            warnings.warn(f"Unknown currency {currency}, using EUR curve", stacklevel=2)
            spot_rates = 0.015 + 0.020 * (1 - np.exp(-maturities / 10))

        return np.asarray(spot_rates)

    def _calculate_diagnostics(self, scenarios_df: pd.DataFrame, method: str) -> dict:
        """
        Calculate diagnostic statistics for generated scenarios.

        Args:
            scenarios_df: Scenarios DataFrame
            method: Generation method ('simple' or 'stochastic')

        Returns:
            Dictionary of diagnostic metrics
        """
        # Calculate mean returns and volatilities for each asset class
        asset_columns = ['interest_rate', 'stock_return', 'bond_return',
                        'real_estate_return', 'inflation']

        mean_returns = {}
        volatilities = {}

        for col in asset_columns:
            mean_returns[col] = float(scenarios_df[col].mean())
            volatilities[col] = float(scenarios_df[col].std())

        # Calculate realized correlations
        corr_matrix = scenarios_df[asset_columns].corr()

        return {
            'mean_returns': mean_returns,
            'volatilities': volatilities,
            'correlations': corr_matrix,
            'num_scenarios': scenarios_df['scenario_id'].nunique(),
            'num_time_periods': len(scenarios_df['time_period'].unique()),
            'method': method
        }

    def _test_martingale(
        self,
        deflators: np.ndarray,
        P0t: np.ndarray,
        equity_index: np.ndarray | None = None,
        real_estate_index: np.ndarray | None = None,
        tolerance: float = 0.01,
    ) -> dict:
        """
        Test the martingale property of deflated assets under the risk-neutral measure.

        Le déflateur D(t) = exp(-∫₀ᵗ r(s)ds) n'est pas un actif : c'est le prix
        d'une obligation zéro-coupon virtuelle de maturité t. Son espérance sous
        la mesure risque-neutre vaut donc P(0,t), le prix de marché de cette
        obligation aujourd'hui — **pas 1**, sauf trivialement à t=0. C'est la
        définition même du pricing risque-neutre : P(0,t) = E^Q[D(t)]. Comparer
        E[D(t)] à 1 pour tout t>0 fait donc échouer le test dès que la courbe des
        taux est positive, quelle que soit la qualité du modèle : ce n'est pas un
        test de martingalité, c'est un test structurellement faux au-delà de t=0
        (voir docs/validation/1b-hypotheses-monde-reel.md pour le détail).

        Pour un actif risqué (action, immobilier), la propriété testée est
        différente : c'est D(t)*Actif(t) qui doit être martingale, donc son
        espérance doit rester égale à Actif(0) (normalisé à 1 ici) pour tout t —
        pas à P(0,t), qui n'a rien à voir avec un actif risqué.

        Args:
            deflators: D(t), (n_scenarios, n_steps). La colonne i vaut D(i*dt) ;
                en particulier deflators[:, 0] == 1 pour tout scénario (D(0)=1).
            P0t: prix zéro-coupon P(0,t), même convention d'indexation que
                deflators (P0t[i] == P(0, i*dt)) — typiquement
                EIOPACalibrator.get_bond_prices(), sourcé de la même courbe que
                celle utilisée pour calibrer le modèle de taux.
            equity_index: indice de rendement total actions (dividendes
                réinvestis), normalisé à 1 en t=0, même convention
                d'indexation. Optionnel : composant ignoré si absent.
            real_estate_index: idem pour l'immobilier (loyers réinvestis).
            tolerance: écart relatif maximal toléré, par composant.

        Returns:
            Un sous-résultat par composant testé (« rates », et « equity » /
            « real_estate » si les index correspondants sont fournis), plus un
            indicateur global ``passes``.
        """
        n_scenarios, n_steps = deflators.shape
        p0t = np.asarray(P0t, dtype=float)[:n_steps]

        result: dict = {'rates': self._martingale_deviation(deflators, p0t)}

        if equity_index is not None:
            target = np.full(n_steps, float(equity_index[:, 0].mean()))
            result['equity'] = self._martingale_deviation(deflators * equity_index, target)

        if real_estate_index is not None:
            target = np.full(n_steps, float(real_estate_index[:, 0].mean()))
            result['real_estate'] = self._martingale_deviation(
                deflators * real_estate_index, target
            )

        # Un écart relatif fixe ne dit rien à lui seul : à 1 000 scénarios,
        # l'erreur type Monte-Carlo dépasse 1 % à 30 ans pour l'immobilier.
        # Un écart échoue s'il est à la fois significatif (au-delà de
        # MARTINGALE_MAX_STANDARD_ERRORS erreurs types) et matériel (au-delà
        # de MARTINGALE_IMMATERIAL_DEVIATION), à une même date.
        for component in result.values():
            component['tolerance'] = tolerance
            component['max_standard_errors_allowed'] = MARTINGALE_MAX_STANDARD_ERRORS
            component['passes'] = component.pop('worst_material_z') < MARTINGALE_MAX_STANDARD_ERRORS

        result['tolerance'] = tolerance
        result['passes'] = all(
            component['passes'] for component in result.values() if isinstance(component, dict)
        )
        return result

    @staticmethod
    def _martingale_adjustment(deflators: np.ndarray, log_returns: np.ndarray) -> np.ndarray:
        """
        Ajustement des log-rendements qui rend la valeur déflatée moyenne exacte.

        Correction de martingale : à chaque date t, l'indice I(t) de chaque
        scénario est multiplié par c(t) = I(0) / moyenne(D(t) * I(t)), de sorte
        que moyenne(D(t) * c(t) * I(t)) = I(0) exactement. Les dates sont
        corrigées en log-rendement : log c(t) - log c(t - 1), le même pour tous
        les scénarios. La forme de la distribution est inchangée ; seul son
        niveau moyen, bruité par l'échantillon, est recalé. Un facteur très
        éloigné de 1 signalerait un biais du modèle, pas du bruit : le test de
        martingale brut le surveille.

        Args:
            deflators: D(t), (n_scenarios, n_dates), colonne 0 = t = 0.
            log_returns: log-rendements de l'indice risque-neutre, même forme,
                colonne 0 nulle.

        Returns:
            Ajustement à ajouter aux log-rendements, (n_dates,), nul en t = 0.
        """
        index = np.exp(np.cumsum(log_returns, axis=1))
        log_factor = np.log(index[:, 0].mean()) - np.log((deflators * index).mean(axis=0))
        return np.diff(log_factor, prepend=0.0)

    @staticmethod
    def _martingale_deviation(samples: np.ndarray, target: np.ndarray) -> dict:
        """
        Écart entre un processus déflaté et sa cible théorique, terme à terme.

        ``samples`` est le processus déflaté scénario par scénario
        (n_scenarios × n_steps). L'erreur type est calculée sur les moyennes
        des paires (lignes i et i + N/2) : ce sont des tirages indépendants,
        que les chocs soient antithétiques ou non. Avec des paires
        antithétiques, une erreur type calculée ligne à ligne serait fausse.
        """
        mean_process = samples.mean(axis=0)
        absolute = np.abs(mean_process - target)
        relative = absolute / np.abs(target)
        half = len(samples) // 2
        pairs = (samples[:half] + samples[half:2 * half]) / 2
        standard_error = pairs.std(axis=0, ddof=1) / np.sqrt(half)
        # La colonne t = 0 est déterministe (erreur type nulle) : on ne la
        # compte que si elle s'écarte de sa cible.
        with np.errstate(divide='ignore', invalid='ignore'):
            z_scores = np.where(
                standard_error > 0, absolute / standard_error,
                np.where(absolute > 1e-12, np.inf, 0.0),
            )
        material = relative > MARTINGALE_IMMATERIAL_DEVIATION
        return {
            'max_absolute_deviation': float(absolute.max()),
            'max_relative_deviation': float(relative.max()),
            'mean_relative_deviation': float(relative.mean()),
            'max_standard_errors': float(z_scores.max()),
            # Pire écart en erreurs types parmi les dates où il est matériel.
            'worst_material_z': float(z_scores[material].max()) if material.any() else 0.0,
            'final_value': float(mean_process[-1]),
            'final_target': float(target[-1]),
            'final_standard_error': float(standard_error[-1]),
        }


# Convenience functions for backward compatibility
def shock_correlation_matrix(rate_real_estate_correlation: float) -> np.ndarray:
    """
    Matrice de corrélation des chocs du chemin stochastique.

    Donnée d'entrée : ``shock_correlations`` des hypothèses de marché (Armel et
    Planchet 2018, tableau 5, complété par estimation pour l'inflation), dans
    l'ordre de :data:`SHOCK_FACTORS`. ``rate_real_estate_correlation`` remplace
    le coefficient taux court / immobilier (sensibilités).
    """
    assumptions = load_market_assumptions()
    if assumptions.shock_correlation_factors != SHOCK_FACTORS:
        raise ValueError(
            f"shock_correlations.factors vaut {assumptions.shock_correlation_factors}, "
            f"le générateur attend {SHOCK_FACTORS}. Alignez l'ordre des facteurs."
        )
    return assumptions.shock_correlation_matrix(rate_real_estate_correlation)


def persistent_inflation(
    shocks: np.ndarray,
    mean: float,
    stationary_volatility: float,
    annual_persistence: float,
    dt: float,
) -> np.ndarray:
    """
    Inflation annuelle persistante : processus d'Ornstein-Uhlenbeck discrétisé exactement.

    x(t + dt) = mean + φ^dt · (x(t) − mean) + σ · √(1 − φ^(2·dt)) · ε(t + dt)

    φ est l'autocorrélation annuelle, σ l'écart-type stationnaire, vers lequel
    la dispersion converge quel que soit le pas. φ = 0 redonne exactement les
    tirages indépendants d'avant. Le départ est la moyenne, faute d'inflation
    observée en entrée : la dispersion des premières années est donc un peu
    plus faible que σ (σ·√(1 − φ²) la première année). ε sont les chocs corrélés du générateur,
    dont les corrélations ont été estimées sur les innovations AR(1)
    (shock_correlations).

    Args:
        shocks: chocs d'inflation (n_scenarios, n_dates), colonne 0 = t = 0.
        mean: inflation moyenne annuelle.
        stationary_volatility: écart-type stationnaire de l'inflation annuelle.
        annual_persistence: φ, dans [0, 1).
        dt: pas de temps en années.

    Returns:
        Inflation annuelle par date, même forme que ``shocks``.
    """
    if not 0.0 <= annual_persistence < 1.0:
        raise ValueError(
            f"Persistance de l'inflation {annual_persistence} hors de [0, 1) : corrigez "
            "inflation.persistence dans les hypothèses de marché."
        )
    phi = annual_persistence ** dt
    innovation = stationary_volatility * np.sqrt(1.0 - phi ** 2)
    rates = np.empty_like(shocks, dtype=float)
    rates[:, 0] = mean
    for t in range(1, shocks.shape[1]):
        rates[:, t] = mean + phi * (rates[:, t - 1] - mean) + innovation * shocks[:, t]
    return rates


def truncate_scenarios(results: dict, horizon: int) -> dict:
    """
    Scénarios générés sur une durée plus longue, ramenés aux ``horizon``
    premières années.

    Le générateur tire les chocs de chaque scénario sur toute la durée
    demandée : deux projections de durées différentes n'ont donc pas les mêmes
    scénarios, même graine. Pour associer deux projections scénario par
    scénario (projections d'une famille), on génère une fois sur la durée la
    plus longue, puis chacune garde ses propres années : le scénario k de l'une
    est alors le scénario k de l'autre, années communes identiques.

    Les diagnostics et le modèle de taux restent ceux de la génération longue ;
    ``metadata['generated_horizon']`` garde sa durée.

    Raises:
        ValueError: ``horizon`` hors de 1 à la durée générée.
    """
    generated = int(results['scenarios']['time_period'].max())
    if not 1 <= horizon <= generated:
        raise ValueError(
            f"Durée de {horizon} an(s) demandée sur des scénarios de {generated} ans : "
            "générez les scénarios sur une durée au moins égale à la projection."
        )
    scenarios = results['scenarios']
    truncated = dict(results)
    truncated['scenarios'] = scenarios[scenarios['time_period'] <= horizon].reset_index(
        drop=True)
    deflators = results.get('deflators')
    if isinstance(deflators, pd.DataFrame):
        keep = [c for c in deflators.columns
                if not c.startswith('t_') or int(c[2:]) <= horizon]
        truncated['deflators'] = deflators[keep]
    valuation = results.get('valuation')
    if valuation:
        truncated['valuation'] = {
            key: value[:, :horizon + 1] if isinstance(value, np.ndarray) else value
            for key, value in valuation.items()
        }
    truncated['metadata'] = {**(results.get('metadata') or {}),
                             'generated_horizon': generated}
    return truncated


def generate_scenarios(config: dict, random_seed: int | None = None) -> dict:
    """
    Generate economic scenarios (convenience function).

    Args:
        config: Configuration dictionary
        random_seed: Random seed for reproducibility

    Returns:
        Results dictionary with scenarios, deflators, metadata, diagnostics

    Example:
        >>> config = {'num_scenarios': 1000, 'time_horizon': 30, 'timestep': 1.0}
        >>> results = generate_scenarios(config)

    Une seule génération à la fois dans le programme : un serveur qui calcule pour
    deux visiteurs en même temps leur donne les mêmes chiffres que l'un après l'autre.
    """
    with _GENERATION_LOCK:
        return ScenarioGenerator(random_seed=random_seed).generate(config)


def quick_scenarios(num_scenarios: int = 1000, time_horizon: int = 30,
                   use_stochastic: bool = False) -> pd.DataFrame:
    """
    Quick scenario generation with default parameters.

    Args:
        num_scenarios: Number of scenarios to generate
        time_horizon: Time horizon in years
        use_stochastic: Use advanced stochastic models

    Returns:
        Scenarios DataFrame

    Example:
        >>> scenarios = quick_scenarios(1000, 30, use_stochastic=True)
    """
    config = {
        'num_scenarios': num_scenarios,
        'time_horizon': time_horizon,
        'timestep': 1.0,
        'use_stochastic': use_stochastic
    }

    generator = ScenarioGenerator()
    results = generator.generate(config)
    return results['scenarios']
