"""
Code court à durée limitée (ADR 0010) : chiffrement, expiration, révocation,
limite d'essais, stockage S3 et écrans.
"""

from __future__ import annotations

import io
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import boto3
import numpy as np
import pytest
from botocore.stub import Stubber

from investment_calculator.market_assumptions import load_market_assumptions
from investment_calculator.modules.family_view import FamilyView
from investment_calculator.placement_catalog import load_placement_catalog
from tests.test_family_link_app import CHILD, PARENTS, _app
from web_ui import share_codes
from web_ui.pipeline import APP_YIELD_CURVE_ID, FAMILY_SCENARIO_YEARS
from web_ui.share_codes import (
    AttemptLimiter,
    CodeError,
    CodeSettings,
    CodeVault,
    S3Store,
    StorageError,
    load_settings,
    normalize_code,
)

NOW = datetime(2026, 12, 22, 12, tzinfo=UTC)
PEPPER = "secret-du-site-pour-les-tests-0123456789"
ENV = {
    'FINANCYOU_CODES_ENDPOINT': "https://s3.exemple.test",
    'FINANCYOU_CODES_REGION': "eu-west-par",
    'FINANCYOU_CODES_BUCKET': "codes-test",
    'FINANCYOU_CODES_ACCESS_KEY': "acces",
    'FINANCYOU_CODES_SECRET_KEY': "cle-secrete",
    'FINANCYOU_CODES_PEPPER': PEPPER,
    'FINANCYOU_CODES_HOST': "Hébergeur d'exemple (France)",
}


class MemoryStore:
    """Stockage en mémoire, avec la date de chaque dépôt."""

    def __init__(self) -> None:
        self.files: dict[tuple[int, str], bytes] = {}
        self.dates: dict[tuple[int, str], datetime] = {}
        self.down = False

    def _check(self) -> None:
        if self.down:
            raise StorageError("Le stockage des codes ne répond pas.")

    def put(self, days: int, name: str, body: bytes) -> None:
        self._check()
        self.files[days, name] = body
        self.dates[days, name] = NOW

    def get(self, days: int, name: str) -> bytes | None:
        self._check()
        return self.files.get((days, name))

    def delete(self, days: int, name: str) -> None:
        self._check()
        self.files.pop((days, name), None)

    def delete_older_than(self, days: int, limit: datetime) -> None:
        self._check()
        for key in [k for k in self.files if k[0] == days and self.dates[k] < limit]:
            del self.files[key]


@pytest.fixture
def store() -> MemoryStore:
    return MemoryStore()


@pytest.fixture
def vault(store: MemoryStore) -> CodeVault:
    return CodeVault(store, PEPPER)


# --- Coffre ----------------------------------------------------------------------

def test_un_code_rend_la_vue_telle_quelle(vault: CodeVault) -> None:
    shared = vault.create('{"montant": "1 000 €"}', 7, now=NOW)
    assert shared.expires_at == NOW + timedelta(days=7)
    assert vault.open(shared.code, now=NOW) == '{"montant": "1 000 €"}'
    # Recopié en minuscules, sans tirets ni préfixe.
    assert vault.open(shared.code[3:].replace("-", " ").lower(), now=NOW)


def test_le_stockage_ne_voit_ni_la_vue_ni_le_code(vault: CodeVault, store: MemoryStore) -> None:
    text = "patrimoine " * 50
    shared = vault.create(text, 7, now=NOW)
    (((_, name), body),) = store.files.items()
    raw = normalize_code(shared.code)
    assert b"patrimoine" not in body and b"\x1f\x8b" not in body[:30]
    assert raw not in name.upper() and raw.encode() not in body
    assert shared.code not in repr(shared)
    # Le code sans le secret du site ne suffit pas.
    with pytest.raises(CodeError, match="inconnu"):
        CodeVault(store, "un-autre-secret-de-plus-de-32-caracteres").open(shared.code, now=NOW)


@pytest.mark.parametrize("days", [1, 7, 30])
def test_un_code_expire_ne_marche_plus_et_s_efface(
        days: int, vault: CodeVault, store: MemoryStore) -> None:
    shared = vault.create("vue", days, now=NOW)
    end = NOW + timedelta(days=days)
    assert vault.open(shared.code, now=end - timedelta(seconds=1)) == "vue"
    with pytest.raises(CodeError, match="expiré"):
        vault.open(shared.code, now=end)
    assert store.files == {}


def test_repousser_l_expiration_dans_le_stockage_rend_la_vue_illisible(
        vault: CodeVault, store: MemoryStore) -> None:
    shared = vault.create("vue", 1, now=NOW)
    ((key, body),) = store.files.items()
    later = int((NOW + timedelta(days=300)).timestamp()).to_bytes(8, "big")
    store.files[key] = body[:4] + later + body[12:]
    with pytest.raises(CodeError, match="abîmée"):
        vault.open(shared.code, now=NOW + timedelta(days=2))


def test_un_code_revoque_est_efface(vault: CodeVault, store: MemoryStore) -> None:
    kept, revoked = vault.create("a", 7, now=NOW), vault.create("b", 7, now=NOW)
    vault.revoke(revoked.code, now=NOW)
    assert len(store.files) == 1 and vault.open(kept.code, now=NOW) == "a"
    with pytest.raises(CodeError, match="révoqué"):
        vault.open(revoked.code, now=NOW)


def test_creer_un_code_efface_les_depots_expires(
        vault: CodeVault, store: MemoryStore) -> None:
    vault.create("vieux", 1, now=NOW)
    vault.create("encore valable", 7, now=NOW)
    vault.create("nouveau", 30, now=NOW + timedelta(days=2))
    assert sorted(days for days, _ in store.files) == [7, 30]


def test_une_duree_non_proposee_est_refusee(vault: CodeVault) -> None:
    with pytest.raises(ValueError, match="non proposée"):
        vault.create("vue", 365, now=NOW)


def test_les_essais_sont_limites(vault: CodeVault) -> None:
    session = AttemptLimiter(3, timedelta(minutes=15))
    shared = vault.create("vue", 7, now=NOW)
    with pytest.raises(CodeError, match="FY-XXXX-XXXX"):
        vault.open("pas un code", session, now=NOW)  # faute de frappe : non comptée
    for typed in ("FY-0000-0000", "FY-0000-0001", "FY-0000-0002"):
        with pytest.raises(CodeError, match="inconnu"):
            vault.open(typed, session, now=NOW)
    # Même le bon code attend ; une autre session, elle, passe.
    with pytest.raises(CodeError, match="réessayez dans 15 min"):
        vault.open(shared.code, session, now=NOW)
    assert vault.open(shared.code, now=NOW) == "vue"
    assert vault.open(shared.code, session, now=NOW + timedelta(minutes=15)) == "vue"


def test_la_limite_du_site_vaut_pour_toutes_les_sessions(vault: CodeVault) -> None:
    shared = vault.create("vue", 7, now=NOW)
    for _ in range(100):
        vault.limiter.record_failure(NOW)
    for attempt in (vault.open, vault.revoke):
        with pytest.raises(CodeError, match="Trop de codes"):
            attempt(shared.code, AttemptLimiter(5, timedelta(minutes=15)), now=NOW)


def test_les_caracteres_ambigus_sont_corriges() -> None:
    assert normalize_code("fy-oil0-abcd") == "0110ABCD"
    assert normalize_code("FY12 3456") == "FY123456"  # FY fait partie de ce code
    for wrong in ("", "FY-1234", "FY-1234-567U", "FY-1234-56789"):
        with pytest.raises(CodeError):
            normalize_code(wrong)


# --- Réglages ----------------------------------------------------------------------

def test_sans_reglage_le_code_court_n_existe_pas() -> None:
    assert load_settings({}) is None


def test_des_reglages_incomplets_disent_ce_qui_manque() -> None:
    settings = load_settings(ENV)
    assert settings is not None
    for secret in ("acces", "cle-secrete", PEPPER):
        assert secret not in repr(settings)
    with pytest.raises(ValueError, match="FINANCYOU_CODES_BUCKET"):
        load_settings({**ENV, 'FINANCYOU_CODES_BUCKET': ""})
    with pytest.raises(ValueError, match="32 caractères"):
        load_settings({**ENV, 'FINANCYOU_CODES_PEPPER': "court"})
    with pytest.raises(ValueError, match="https://"):
        load_settings({**ENV, 'FINANCYOU_CODES_ENDPOINT': "http://s3.exemple.test"})


# --- Stockage S3 --------------------------------------------------------------------

@pytest.fixture
def s3() -> Iterator[tuple[S3Store, Stubber]]:
    client = boto3.client("s3", region_name="eu-west-par", aws_access_key_id="a",
                          aws_secret_access_key="b")
    settings = CodeSettings(endpoint="", region="", bucket="codes", access_key="",
                            secret_key="", pepper="", host="")
    with Stubber(client) as stub:
        yield S3Store(settings, client), stub
        stub.assert_no_pending_responses()


def test_le_premier_depot_pose_les_regles_sans_effacer_les_autres(s3) -> None:
    store, stub = s3
    other = {'ID': "autre", 'Status': "Enabled", 'Filter': {'Prefix': "x/"},
             'Expiration': {'Days': 3}}
    stub.add_response('get_bucket_lifecycle_configuration', {'Rules': [other]},
                      {'Bucket': "codes"})
    ours = [{'ID': f"financyou-codes-{d}j", 'Status': "Enabled",
             'Filter': {'Prefix': f"{d}j/"}, 'Expiration': {'Days': d}} for d in (1, 7, 30)]
    stub.add_response('put_bucket_lifecycle_configuration', {},
                      {'Bucket': "codes", 'LifecycleConfiguration': {'Rules': [other, *ours]}})
    for name in ("n", "m"):  # les règles ne sont vérifiées qu'une fois
        stub.add_response('put_object', {}, {'Bucket': "codes", 'Key': f"7j/{name}",
                                             'Body': b"x"})
    store.put(7, "n", b"x")
    store.put(7, "m", b"x")


def test_des_regles_refusees_n_empechent_pas_le_depot(s3, caplog) -> None:
    store, stub = s3
    stub.add_client_error('get_bucket_lifecycle_configuration', "AccessDenied")
    stub.add_response('put_object', {})
    store.put(1, "n", b"x")
    assert "Règles d'effacement non posées" in caplog.text


def test_un_depot_absent_n_est_pas_une_panne(s3) -> None:
    store, stub = s3
    stub.add_client_error('get_object', "NoSuchKey")
    assert store.get(7, "n") is None
    stub.add_response('get_object', {'Body': io.BytesIO(b"x")})
    assert store.get(7, "n") == b"x"
    stub.add_client_error('get_object', "AccessDenied")
    with pytest.raises(StorageError, match="ne répond pas"):
        store.get(7, "n")


def test_l_effacement_suit_toutes_les_pages(s3) -> None:
    store, stub = s3
    old, recent = NOW - timedelta(days=9), NOW
    stub.add_response('list_objects_v2', {
        'IsTruncated': True, 'NextContinuationToken': "suite",
        'Contents': [{'Key': "7j/a", 'LastModified': old}]}, {'Bucket': "codes", 'Prefix': "7j/"})
    stub.add_response('delete_object', {}, {'Bucket': "codes", 'Key': "7j/a"})
    stub.add_response('list_objects_v2', {
        'IsTruncated': False, 'Contents': [{'Key': "7j/b", 'LastModified': recent},
                                           {'Key': "7j/c", 'LastModified': old}]},
        {'Bucket': "codes", 'Prefix': "7j/", 'ContinuationToken': "suite"})
    stub.add_response('delete_object', {}, {'Bucket': "codes", 'Key': "7j/c"})
    store.delete_older_than(7, NOW - timedelta(days=7))


# --- Écrans --------------------------------------------------------------------------

@pytest.fixture
def site(monkeypatch: pytest.MonkeyPatch, store: MemoryStore) -> Iterator[MemoryStore]:
    """Site réglé pour le code court, sur un stockage en mémoire."""
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(share_codes, "S3Store", lambda settings: store)
    share_codes.open_vault.cache_clear()
    yield store
    share_codes.open_vault.cache_clear()


def _button(app, label):
    return next(b for b in app.button if b.label == label)


def _view() -> FamilyView:
    size = 100
    return FamilyView(
        created_on=date.today(), author_age=66, end_age=98, children=2,
        scenario_years=FAMILY_SCENARIO_YEARS, random_seed=42,
        market_assumptions_id=load_market_assumptions().id, yield_curve_id=APP_YIELD_CURVE_ID,
        tax_regime_id=load_placement_catalog('fr-2026').regime.id,
        scenario_ids=tuple(f"S{k}" for k in range(size)),
        transmission_years=np.full(size, 32), net_per_child=np.full(size, 1e5),
        exhausted=np.zeros(size, dtype=bool))


def test_l_ecran_cree_puis_revoque_un_code(site: MemoryStore) -> None:
    app = _app(PARENTS)
    _button(app, "Lancer la projection").click().run()
    app.checkbox(key="share_consent").check().run()
    _button(app, "Préparer la vue").click().run()
    assert any("Hébergeur d'exemple (France)" in m.value for m in app.markdown)
    assert _button(app, "Créer le code").disabled  # pas de dépôt sans accord
    app.checkbox(key="share_code_consent").check().run()
    app.radio(key="share_code_days").set_value(1).run()
    _button(app, "Créer le code").click().run()
    assert not app.exception and not app.error
    assert [days for days, _ in site.files] == [1]
    (shared,) = app.session_state['share_codes']
    assert shared.code in [c.value for c in app.code]
    # Le code rend exactement la vue préparée.
    sent = CodeVault(site, PEPPER).open(shared.code)
    assert sent == app.session_state['shared_view']['view'].to_json()
    _button(app, "Révoquer ce code").click().run()
    assert not app.exception and not app.error
    assert site.files == {} and app.session_state['share_codes'] == []
    assert any("Code révoqué" in s.value for s in app.success)


def test_l_ecran_associe_un_code(site: MemoryStore) -> None:
    code = CodeVault(site, PEPPER).create(_view().to_json(), 7).code
    app = _app(CHILD)
    app.text_input(key="family_code").input("FY-0000-0000")
    _button(app, "Associer ce code").click().run()
    assert any("Code inconnu" in e.value for e in app.error)
    assert app.session_state['family_link'] is None
    app.text_input(key="family_code").input(code.lower())
    _button(app, "Associer ce code").click().run()
    assert not app.exception and not app.error
    link = app.session_state['family_link']
    assert link['from_parents'] and not link['counted']
    assert (link['view'].net_per_child == 1e5).all()


def test_l_ecran_dit_que_le_stockage_ne_repond_pas(site: MemoryStore) -> None:
    app = _app(CHILD)
    site.down = True
    app.text_input(key="family_code").input("FY-0000-0000")
    _button(app, "Associer ce code").click().run()
    assert not app.exception
    assert any("ne répond pas" in e.value for e in app.error)


def test_sans_reglage_l_ecran_ne_propose_que_le_fichier(
        monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ENV:
        monkeypatch.delenv(name, raising=False)
    app = _app(CHILD)
    assert not app.exception
    assert "Associer ce code" not in [b.label for b in app.button]
    monkeypatch.setenv('FINANCYOU_CODES_BUCKET', "codes-test")
    app.run()
    assert any("Code court mal réglé" in w.value for w in app.warning)
