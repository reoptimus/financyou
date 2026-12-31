"""
Réception des visites et des inscriptions (``landing/server/collecte.php``),
exécutée par le serveur de PHP contre un faux Brevo et une base SQLite.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

import pytest

SERVER = Path(__file__).parents[1] / "landing" / "server"
SITE = "https://exemple.fr"


def _php_ready() -> bool:
    if shutil.which("php") is None:
        return False
    modules = subprocess.run(["php", "-m"], capture_output=True, text=True, check=True).stdout
    return {"curl", "pdo_sqlite"} <= set(modules.lower().split())


pytestmark = pytest.mark.skipif(not _php_ready(), reason="PHP avec curl et pdo_sqlite absent")


class Collector:
    def __init__(self, folder: Path) -> None:
        self.received: list[tuple[str | None, dict[str, Any]]] = []
        self.reply: tuple[int, dict[str, Any]] = (201, {})
        self.database = folder / "base.sqlite"
        self.log = folder / "php.log"
        collector = self

        class Brevo(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers['Content-Length']))
                collector.received.append((self.headers['api-key'], json.loads(body)))
                status, answer = collector.reply
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(answer).encode())

            def log_message(self, *args: Any) -> None:
                """Silence : le journal du faux serveur n'aide pas à lire un échec."""

        self.brevo = HTTPServer(("127.0.0.1", 0), Brevo)
        threading.Thread(target=self.brevo.serve_forever, daemon=True).start()
        config = folder / "config.php"
        config.write_text(f"""<?php return [
            'site_url' => '{SITE}', 'db_dsn' => 'sqlite:{self.database}',
            'db_user' => null, 'db_password' => null, 'brevo_key' => 'cle-de-test',
            'brevo_list' => 7, 'brevo_template' => 3, 'daily_signups' => 2,
            'brevo_url' => 'http://127.0.0.1:{self.brevo.server_port}/',
        ];""", encoding='utf-8')
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        with self.log.open("w") as log:
            self.php = subprocess.Popen(
                ["php", "-S", f"127.0.0.1:{self.port}", "-t", str(SERVER)],
                stdout=log, stderr=log,
                env={**os.environ, 'FINANCYOU_LANDING_CONFIG': str(config), 'NO_PROXY': '*'})
        for _ in range(100):
            with socket.socket() as probe:
                if probe.connect_ex(("127.0.0.1", self.port)) == 0:
                    return
            time.sleep(0.05)
        raise RuntimeError(f"PHP n'a pas démarré : {self.log.read_text()}")

    def post(self, payload: Any, origin: str = SITE) -> int:
        request = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/collecte.php", data=json.dumps(payload).encode(),
            headers={'Content-Type': 'application/json', 'Origin': origin})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(request, timeout=10) as response:
                return response.status
        except urllib.error.HTTPError as error:
            return error.code

    def counts(self) -> dict[tuple[str, str], int]:
        with sqlite3.connect(self.database) as base:
            rows = base.execute("SELECT event, variant, total FROM landing_counts").fetchall()
        return {(event, variant): total for event, variant, total in rows}

    def close(self) -> None:
        self.php.terminate()
        self.php.wait(timeout=10)
        self.brevo.shutdown()


@pytest.fixture
def collector(tmp_path: Path) -> Iterator[Collector]:
    running = Collector(tmp_path)
    yield running
    running.close()


def _signup(email: str = "prenom@exemple.fr", **more: Any) -> dict[str, Any]:
    return {'event': 'signup', 'variant': 'b', 'email': email, 'drawn': True, **more}


def test_les_visites_sont_comptees_par_version(collector: Collector) -> None:
    for variant in "aabisg":
        assert collector.post({'event': 'visit', 'variant': variant}) == 200
    assert collector.counts() == {('visit', 'a'): 2, ('visit', 'b'): 1, ('visit', 'i'): 1,
                                  ('visit', 's'): 1, ('visit', 'g'): 1}
    assert collector.received == []


def test_une_inscription_part_chez_brevo_et_n_est_pas_gardee(collector: Collector) -> None:
    assert collector.post(_signup()) == 200
    key, sent = collector.received[0]
    assert key == "cle-de-test"
    assert sent == {
        'email': "prenom@exemple.fr", 'includeListIds': [7], 'templateId': 3,
        'redirectionUrl': f"{SITE}/confirmation.html",
        'attributes': {'PAGE_VERSION': 'b', 'PAGE_TIRAGE': 'oui'},
    }
    assert collector.counts() == {('signup', 'b'): 1}
    assert b"prenom" not in collector.database.read_bytes()
    assert "prenom" not in collector.log.read_text()


def test_hors_tirage_l_inscription_est_comptee_a_part(collector: Collector) -> None:
    assert collector.post(_signup(drawn=False)) == 200
    assert collector.counts() == {('signup_direct', 'b'): 1}


def test_un_echec_de_brevo_est_dit_et_non_compte(collector: Collector) -> None:
    collector.reply = (401, {'code': 'unauthorized'})
    assert collector.post(_signup()) == 502
    assert collector.counts() == {}
    assert "unauthorized" in collector.log.read_text()


def test_une_adresse_deja_inscrite_ne_se_devine_pas(collector: Collector) -> None:
    collector.reply = (400, {'code': 'duplicate_request'})
    assert collector.post(_signup()) == 200
    assert collector.counts() == {}


def test_plafond_d_inscriptions_du_jour(collector: Collector) -> None:
    statuses = [collector.post(_signup(f"p{k}@exemple.fr")) for k in range(3)]
    assert statuses == [200, 200, 429]
    assert len(collector.received) == 2


def test_demandes_refusees(collector: Collector) -> None:
    assert collector.post({'event': 'visit', 'variant': 'a'}, origin="https://ailleurs.fr") == 403
    assert collector.post({'event': 'visit', 'variant': 'z'}) == 400
    assert collector.post(["visit"]) == 400
    assert collector.post(_signup("pas-une-adresse")) == 400
    assert collector.post(_signup(remplissage="x" * 3000)) == 400
    assert collector.received == []
