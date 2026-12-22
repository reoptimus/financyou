"""
Code court à durée limitée pour partager une vue avec un proche (ADR 0010).

L'auteur dépose sa vue chiffrée dans un stockage de fichiers et donne le code à
son proche, qui la relit. Le code n'est jamais enregistré : il donne, avec un
secret propre au site, le nom du dépôt et la clé de chiffrement. Le stockage ne
voit donc que des octets illisibles, une durée et une date d'expiration.

Les réglages viennent de variables d'environnement (les « secrets » de
l'hébergeur). Sans aucune d'elles, le code court n'est pas proposé et le partage
par fichier reste seul.
"""

from __future__ import annotations

import gzip
import hashlib
import logging
import math
import os
import secrets
import struct
import threading
from collections import deque
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from typing import Any, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

logger = logging.getLogger(__name__)

__all__ = [
    "DURATIONS", "AttemptLimiter", "CodeError", "CodeSettings", "CodeVault", "S3Store",
    "SharedCode", "StorageError", "load_settings", "normalize_code", "open_vault",
]

# Durées proposées, en jours.
DURATIONS: dict[int, str] = {1: "24 heures", 7: "7 jours", 30: "30 jours"}

# Sans I, L, O ni U : un code dicté ou recopié ne se confond pas.
ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LENGTH = 8  # 32^8, soit environ mille milliards de codes
_LOOKALIKES = str.maketrans({"O": "0", "I": "1", "L": "1"})

_MAGIC = b"FYC1"
_HEADER = struct.Struct(">4sQ")  # format, puis expiration en secondes depuis 1970
_NONCE_SIZE = 12
MIN_PEPPER_LENGTH = 32
_RULE_PREFIX = "financyou-codes-"

_ENV = {
    "endpoint": "FINANCYOU_CODES_ENDPOINT",
    "region": "FINANCYOU_CODES_REGION",
    "bucket": "FINANCYOU_CODES_BUCKET",
    "access_key": "FINANCYOU_CODES_ACCESS_KEY",
    "secret_key": "FINANCYOU_CODES_SECRET_KEY",
    "pepper": "FINANCYOU_CODES_PEPPER",
    "host": "FINANCYOU_CODES_HOST",
}


class CodeError(ValueError):
    """Code refusé : mal recopié, inconnu, expiré, révoqué, ou trop d'essais."""


class StorageError(RuntimeError):
    """Le stockage des codes ne répond pas ou refuse la demande."""


@dataclass(frozen=True)
class CodeSettings:
    """
    Réglages du stockage. ``pepper`` est le secret du site ; ``host`` nomme
    l'hébergeur et son pays, tels qu'ils sont affichés à l'utilisateur.
    """

    endpoint: str
    region: str
    bucket: str
    access_key: str = field(repr=False)
    secret_key: str = field(repr=False)
    pepper: str = field(repr=False)
    host: str


def load_settings(environ: Mapping[str, str] | None = None) -> CodeSettings | None:
    """
    Réglages lus dans l'environnement, ou ``None`` si aucun n'est posé.

    Raises:
        ValueError: réglages incomplets, ou secret du site trop court.
    """
    environ = os.environ if environ is None else environ
    values = {name: environ.get(variable, "").strip() for name, variable in _ENV.items()}
    if not any(values.values()):
        return None
    missing = [_ENV[name] for name, value in values.items() if not value]
    if missing:
        raise ValueError(
            "Code court mal réglé : il manque " + ", ".join(missing)
            + ". Ajoutez ces variables aux secrets de l'hébergement."
        )
    if not values["endpoint"].startswith("https://"):
        raise ValueError(
            f"Code court mal réglé : {_ENV['endpoint']} doit commencer par https://."
        )
    if len(values["pepper"]) < MIN_PEPPER_LENGTH:
        raise ValueError(
            f"Code court mal réglé : {_ENV['pepper']} doit compter au moins "
            f"{MIN_PEPPER_LENGTH} caractères tirés au hasard."
        )
    return CodeSettings(**values)


def normalize_code(typed: str) -> str:
    """
    Les 8 caractères utiles d'un code saisi, quels que soient les tirets, les
    espaces et la casse ; O se lit 0, I et L se lisent 1.

    Raises:
        CodeError: ce n'est pas la forme d'un code.
    """
    text = "".join(typed.upper().replace("-", " ").split())
    if len(text) == CODE_LENGTH + 2 and text.startswith("FY"):
        text = text[2:]
    text = text.translate(_LOOKALIKES)
    if len(text) != CODE_LENGTH or any(c not in ALPHABET for c in text):
        raise CodeError(
            "Ce n'est pas un code FinancYou : il s'écrit FY-XXXX-XXXX. Vérifiez-le "
            "auprès de votre proche."
        )
    return text


def _new_code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))


def _display(code: str) -> str:
    return f"FY-{code[:4]}-{code[4:]}"


class Store(Protocol):
    """Dépôt de fichiers, rangés par durée (en jours) puis par nom."""

    def put(self, days: int, name: str, body: bytes) -> None: ...
    def get(self, days: int, name: str) -> bytes | None: ...
    def delete(self, days: int, name: str) -> None: ...
    def delete_older_than(self, days: int, limit: datetime) -> None: ...


class S3Store:
    """
    Stockage compatible S3 (OVHcloud Object Storage). Un répertoire par durée,
    pour qu'une règle du stockage efface les dépôts même si le site ne sert plus.
    """

    def __init__(self, settings: CodeSettings, client: Any = None) -> None:
        self._bucket = settings.bucket
        self._client = client or boto3.client(
            "s3", endpoint_url=settings.endpoint, region_name=settings.region,
            aws_access_key_id=settings.access_key,
            aws_secret_access_key=settings.secret_key,
            config=Config(signature_version="s3v4", connect_timeout=5, read_timeout=15,
                          retries={"max_attempts": 2},
                          # Les stockages compatibles S3 n'acceptent pas tous les
                          # sommes de contrôle ajoutées d'office par boto3.
                          request_checksum_calculation="when_required",
                          response_checksum_validation="when_required"),
        )
        self._rules_checked = False

    @staticmethod
    def _key(days: int, name: str) -> str:
        return f"{days}j/{name}"

    def put(self, days: int, name: str, body: bytes) -> None:
        self._ensure_expiry_rules()
        self._call("put_object", Key=self._key(days, name), Body=body)

    def get(self, days: int, name: str) -> bytes | None:
        try:
            answer = self._client.get_object(Bucket=self._bucket, Key=self._key(days, name))
            return bytes(answer["Body"].read())
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                return None
            raise _unavailable(error) from error
        except BotoCoreError as error:
            raise _unavailable(error) from error

    def delete(self, days: int, name: str) -> None:
        self._call("delete_object", Key=self._key(days, name))

    def delete_older_than(self, days: int, limit: datetime) -> None:
        for item in self._objects(f"{days}j/"):
            if item["LastModified"] < limit:
                self._call("delete_object", Key=item["Key"])

    def _objects(self, prefix: str) -> Iterator[dict[str, Any]]:
        token: dict[str, str] = {}
        while True:
            page = self._call("list_objects_v2", Prefix=prefix, **token)
            yield from page.get("Contents", ())
            if not page.get("IsTruncated"):
                return
            token = {"ContinuationToken": page["NextContinuationToken"]}

    def _call(self, operation: str, **arguments: Any) -> dict[str, Any]:
        try:
            answer: dict[str, Any] = getattr(self._client, operation)(
                Bucket=self._bucket, **arguments)
            return answer
        except (ClientError, BotoCoreError) as error:
            raise _unavailable(error) from error

    def _ensure_expiry_rules(self) -> None:
        """
        Pose, une fois par démarrage, une règle d'effacement par durée, sans
        toucher aux autres règles du conteneur. Un refus n'empêche pas le
        partage : l'application efface elle-même les dépôts expirés.
        """
        if self._rules_checked:
            return
        self._rules_checked = True
        try:
            try:
                rules = self._client.get_bucket_lifecycle_configuration(
                    Bucket=self._bucket).get("Rules", [])
            except ClientError as error:
                code = error.response.get("Error", {}).get("Code")
                if code != "NoSuchLifecycleConfiguration":
                    raise
                rules = []
            known = {rule.get("ID") for rule in rules}
            added = [{"ID": f"{_RULE_PREFIX}{days}j", "Status": "Enabled",
                      "Filter": {"Prefix": f"{days}j/"}, "Expiration": {"Days": days}}
                     for days in DURATIONS if f"{_RULE_PREFIX}{days}j" not in known]
            if added:
                self._client.put_bucket_lifecycle_configuration(
                    Bucket=self._bucket, LifecycleConfiguration={"Rules": [*rules, *added]})
        except (ClientError, BotoCoreError) as error:
            logger.warning(
                "Règles d'effacement non posées sur le conteneur (%s) : autorisez "
                "s3:PutLifecycleConfiguration à l'utilisateur, ou créez dans la console "
                "une expiration de 1, 7 et 30 jours sur 1j/, 7j/ et 30j/.", error)


def _unavailable(error: Exception) -> StorageError:
    logger.error("Stockage des codes courts : %s", error)
    return StorageError(
        "Le stockage des codes ne répond pas. Réessayez dans quelques minutes, ou "
        "partagez le fichier de vue."
    )


class AttemptLimiter:
    """Nombre d'essais manqués permis sur une période glissante."""

    def __init__(self, failures: int, period: timedelta) -> None:
        self._failures = failures
        self._period = period
        self._times: deque[datetime] = deque()
        self._lock = threading.Lock()

    def check(self, now: datetime) -> None:
        """
        Raises:
            CodeError: trop d'essais manqués récents.
        """
        with self._lock:
            while self._times and now - self._times[0] >= self._period:
                self._times.popleft()
            if len(self._times) >= self._failures:
                wait = self._period - (now - self._times[0])
                minutes = math.ceil(wait.total_seconds() / 60)
                raise CodeError(
                    f"Trop de codes refusés : réessayez dans {minutes} min, ou demandez "
                    "le fichier de vue à votre proche."
                )

    def record_failure(self, now: datetime) -> None:
        with self._lock:
            self._times.append(now)


def session_limiter() -> AttemptLimiter:
    """Limite d'une session de navigateur : 5 codes refusés par quart d'heure."""
    return AttemptLimiter(5, timedelta(minutes=15))


@dataclass(frozen=True)
class SharedCode:
    """Code créé : son texte à transmettre et sa date d'expiration (UTC)."""

    code: str = field(repr=False)
    expires_at: datetime


class CodeVault:
    """
    Dépose, relit et révoque des vues sous un code court.

    La limite d'essais ``limiter`` vaut pour tout le site : recharger la page
    remet à zéro celle de la session, pas celle-ci. Elle vit dans la mémoire du
    processus ; un site servi par plusieurs processus en a une par processus.
    """

    def __init__(self, store: Store, pepper: str) -> None:
        self._store = store
        self._pepper = pepper.encode()
        self.limiter = AttemptLimiter(100, timedelta(hours=1))

    def create(self, text: str, days: int, *, now: datetime | None = None) -> SharedCode:
        """
        Chiffre ``text``, le dépose pour ``days`` jours et rend son code.

        Raises:
            ValueError: durée non proposée.
            StorageError: stockage indisponible.
        """
        if days not in DURATIONS:
            raise ValueError(
                f"Durée de {days} jours non proposée : choisissez parmi {list(DURATIONS)}."
            )
        now = now or datetime.now(UTC)
        self._purge(now)
        expires_at = now + timedelta(days=days)
        code = _new_code()
        name, key = self._derive(code)
        header = _HEADER.pack(_MAGIC, int(expires_at.timestamp()))
        nonce = os.urandom(_NONCE_SIZE)
        sealed = AESGCM(key).encrypt(nonce, gzip.compress(text.encode()), header)
        self._store.put(days, name, header + nonce + sealed)
        return SharedCode(_display(code), expires_at)

    def open(self, typed: str, *limiters: AttemptLimiter, now: datetime | None = None) -> str:
        """
        Texte déposé sous ce code.

        Raises:
            CodeError: code mal écrit, inconnu, expiré ou révoqué, ou trop d'essais.
            StorageError: stockage indisponible.
        """
        now = now or datetime.now(UTC)
        days, name, key, body = self._find(typed, limiters, now)
        header, rest = body[:_HEADER.size], body[_HEADER.size:]
        try:
            packed = AESGCM(key).decrypt(rest[:_NONCE_SIZE], rest[_NONCE_SIZE:], header)
        except (InvalidTag, ValueError) as error:
            raise CodeError(
                "Cette vue est abîmée dans le stockage : demandez un nouveau code à "
                "votre proche."
            ) from error
        return gzip.decompress(packed).decode()

    def revoke(self, typed: str, *limiters: AttemptLimiter,
               now: datetime | None = None) -> None:
        """
        Efface la vue déposée sous ce code.

        Raises:
            CodeError: code mal écrit, inconnu, expiré ou déjà révoqué, ou trop d'essais.
            StorageError: stockage indisponible.
        """
        days, name, _, _ = self._find(typed, limiters, now or datetime.now(UTC))
        self._store.delete(days, name)

    def _find(self, typed: str, limiters: tuple[AttemptLimiter, ...],
              now: datetime) -> tuple[int, str, bytes, bytes]:
        code = normalize_code(typed)
        limiters = (self.limiter, *limiters)
        for limiter in limiters:
            limiter.check(now)
        name, key = self._derive(code)
        for days in DURATIONS:
            body = self._store.get(days, name)
            if body is None:
                continue
            if self._expired(body, now):
                self._store.delete(days, name)
                break
            return days, name, key, body
        for limiter in limiters:
            limiter.record_failure(now)
        raise CodeError(
            "Code inconnu, expiré ou révoqué. Vérifiez-le, ou demandez un nouveau code "
            "à votre proche."
        )

    @staticmethod
    def _expired(body: bytes, now: datetime) -> bool:
        """Expiré, ou illisible : dans les deux cas, rien à rendre."""
        if len(body) < _HEADER.size + _NONCE_SIZE:
            return True
        magic, expires = _HEADER.unpack_from(body)
        return bool(magic != _MAGIC or now.timestamp() >= expires)

    def _derive(self, code: str) -> tuple[str, bytes]:
        """
        Nom du dépôt et clé de chiffrement, tirés du code et du secret du site.
        Le calcul est lent exprès (scrypt) : essayer tous les codes sur une
        copie du stockage coûterait trop cher, même secret du site connu.
        """
        derived = hashlib.scrypt(code.encode(), salt=self._pepper, n=2**15, r=8, p=1,
                                 maxmem=2**26, dklen=64)
        return derived[:32].hex(), derived[32:]

    def _purge(self, now: datetime) -> None:
        """Efface les dépôts expirés ; un échec n'empêche pas de créer un code."""
        try:
            for days in DURATIONS:
                self._store.delete_older_than(days, now - timedelta(days=days))
        except StorageError:
            logger.warning("Dépôts expirés non effacés cette fois.")


@lru_cache(maxsize=1)
def open_vault(settings: CodeSettings) -> CodeVault:
    """Coffre du site, unique par processus : sa limite d'essais vaut pour tous."""
    return CodeVault(S3Store(settings), settings.pepper)
