// Sorties de référence du modèle Nos Gestes Climat. Voir README.md.
import { createRequire } from 'module';
const require = createRequire(import.meta.url);
const publicodes = require('publicodes');
const Engine = publicodes.default || publicodes;
const rules = require('./node_modules/@incubateur-ademe/nosgestesclimat/public/co2-model.FR-lang.fr.json');
const quiet = { log() {}, warn() {}, error() {} };
const engine = new Engine(rules, {
  logger: quiet,
  strict: { situation: false, noOrphanRule: false, checkPossibleValues: false, noCycleRuntime: false },
});

const read = (rule) => engine.evaluate(rule).nodeValue ?? 0;
const run = (situation, rulesToRead) => {
  engine.setSituation(situation);
  return Object.fromEntries(Object.entries(rulesToRead).map(([key, rule]) => [key, read(rule)]));
};

const C = 'logement . chauffage . ';
const home = (energy, extra = {}) => ({
  [C + 'mode']: "'individuel'", [C + 'principal']: `'${energy}'`, [C + 'principal . ecs']: "'identique'",
  'logement . surface': 100, 'logement . habitants': 1,
  [C + 'bouteille gaz . présent']: 'non', [C + 'appoint . électricité . présent']: 'non',
  [C + 'appoint . bois . présent']: 'non', [C + 'chauffe eau solaire . présent']: 'non',
  'logement . climatisation . sans PAC air air . présent': 'non',
  'logement . électricité . photovoltaique . présent': 'non', ...extra,
});
const homeRules = { fuel_kg: C + 'empreinte totale', electricity_kg: 'logement . électricité . réseau' };
const ENERGIES = {
  gas: 'gaz', fuel_oil: 'fioul', propane: 'citerne propane', electricity: 'électricité',
  heat_pump: 'PAC air eau', district_heating: 'réseau de chaleur',
};

const V = 'transport . voiture . ';
const car = (power, size) => ({
  [V + 'utilisateur']: "'propriétaire'", [V + 'gabarit']: `'${size}'`, [V + 'km']: 12000, [V + 'voyageurs']: 1,
  ...(power === 'electric'
    ? { [V + 'motorisation']: "'électrique'", [V + 'électrique . recharge à domicile']: "'jamais domicile'" }
    : { [V + 'motorisation']: "'thermique'",
        [V + 'thermique . carburant']: power === 'diesel' ? "'gazole B7 ou B10'" : "'essence E5 ou E10'" }),
});
const carRules = { use_kg: V + 'empreinte . usage', manufacturing_kg: V + 'barème construction' };
const SIZES = { small: 'petite', medium: 'moyenne', large: 'grande berline' };

const output = {
  model: '@incubateur-ademe/nosgestesclimat 5.5.0',
  home_average_100m2: {}, home_dpe_d_100m2: {}, cars_12000km: {},
};
for (const [key, energy] of Object.entries(ENERGIES)) {
  output.home_average_100m2[key] = run(home(energy), homeRules);
  output.home_dpe_d_100m2[key] = run(
    home(energy, { [C + 'saisie précision consommation']: "'DPE'", [C + 'précision consommation . saisie DPE']: "'D'" }),
    homeRules);
}
output.home_exact_gas = run(
  home('gaz', { [C + 'saisie précision consommation']: "'conso exactes'",
    [C + 'gaz . consommation précise']: 12000, 'logement . électricité . réseau . consommation précise': 2500 }),
  { fuel_kg: C + 'empreinte gaz', electricity_kg: 'logement . électricité . réseau' });
for (const power of ['petrol', 'diesel', 'electric'])
  for (const [key, size] of Object.entries(SIZES))
    output.cars_12000km[`${power}_${key}`] = run(car(power, size), carRules);
output.flights_3h_16h = run({
  'transport . avion . usager': 'oui', 'transport . avion . vols annuels . heures court courrier . saisie': 3,
  'transport . avion . vols annuels . heures moyen et long courrier . saisie': 16,
}, { kg: 'transport . avion' });
output.train_3000km = run({ 'transport . train . usager': 'oui', 'transport . train . km': 3000 }, { kg: 'transport . train' });
output.average_person = run({}, {
  food: 'alimentation', goods: 'divers', services: 'services sociétaux',
  home_construction: 'logement . construction', total: 'bilan',
});
console.log(JSON.stringify(output, null, 2));
