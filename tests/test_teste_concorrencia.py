"""Trava do teste de concorrência: nunca disparar mais pedidos simultâneos do que
a concorrência reservada de `registrar_interesse` (limite de 10 Lambdas
simultâneas do Learner Lab). A URL aponta para uma porta fechada: se a trava
falhar, o script tenta conectar e o teste percebe pela saída."""

import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
SCRIPT = RAIZ / "scripts" / "teste_concorrencia.py"
API_FECHADA = "http://127.0.0.1:9"


def _rodar(*args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), API_FECHADA, "livro-x", *args],
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.parametrize("n", ["5", "20"])
def test_recusa_mais_de_4_pedidos_simultaneos(n):
    proc = _rodar(n)
    assert proc.returncode == 2
    assert "no máximo 4" in proc.stderr
    assert "Pedidos simultâneos" not in proc.stdout  # nada foi enviado


def test_aceita_4_pedidos():
    proc = _rodar("4")
    assert "no máximo 4" not in proc.stderr
    assert "Pedidos simultâneos: 4" in proc.stdout
