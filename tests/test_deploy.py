"""Testa o deploy.sh com um `aws` falso no PATH: nenhuma chamada sai para a AWS.

O `aws` falso grava cada invocação (lista de argumentos, em JSON) num arquivo
de registro e devolve respostas prontas para as consultas que o script faz.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parent.parent
API_URL = "https://abc123.execute-api.us-east-1.amazonaws.com"

AWS_FALSO = """#!{python}
import json, os, sys
args = sys.argv[1:]
with open(os.environ["AWS_FALSO_LOG"], "a") as f:
    f.write(json.dumps(args) + "\\n")
com_site = os.environ.get("AWS_FALSO_SITE") == "1"
texto = " ".join(args)
if args[:2] == ["sts", "get-caller-identity"]:
    print("123456789012")
elif args[:2] == ["cloudformation", "describe-stacks"]:
    if "StackStatus" in texto:
        print("CREATE_COMPLETE")
    elif "'ApiUrl'" in texto:
        print("{api}")
    elif "'TopicoArn'" in texto:
        print("arn:aws:sns:us-east-1:123456789012:sebo-notificacoes")
    elif "'SiteUrl'" in texto:
        print("http://site.exemplo" if com_site else "")
    elif "'SiteBucket'" in texto:
        print("sebo-sitebucket-xyz" if com_site else "")
"""


@pytest.fixture
def projeto(tmp_path):
    """Cópia do que o deploy.sh usa, para não escrever no build/ do repositório."""
    destino = tmp_path / "repo"
    destino.mkdir()
    shutil.copy2(RAIZ / "deploy.sh", destino / "deploy.sh")
    for d in ("infra", "lambdas", "sebo", "web"):
        shutil.copytree(RAIZ / d, destino / d, ignore=shutil.ignore_patterns("__pycache__"))
    (destino / "scripts").mkdir()
    shutil.copy2(RAIZ / "scripts" / "empacotar.py", destino / "scripts" / "empacotar.py")

    binarios = tmp_path / "bin"
    binarios.mkdir()
    aws = binarios / "aws"
    aws.write_text(AWS_FALSO.format(python=sys.executable, api=API_URL))
    aws.chmod(aws.stat().st_mode | stat.S_IEXEC)
    return destino, binarios, tmp_path / "chamadas.log"


def _rodar(projeto, com_site, **variaveis):
    destino, binarios, log = projeto
    env = {k: v for k, v in os.environ.items() if k not in ("SITE", "VARREDURA")}
    env.update(variaveis)
    env["PATH"] = f"{binarios}{os.pathsep}{env['PATH']}"
    env["AWS_FALSO_LOG"] = str(log)
    env["AWS_FALSO_SITE"] = "1" if com_site else "0"
    proc = subprocess.run(
        ["bash", str(destino / "deploy.sh")],
        capture_output=True,
        text=True,
        env=env,
    )
    chamadas = (
        [json.loads(linha) for linha in log.read_text().splitlines()] if log.exists() else []
    )
    return proc, chamadas


def _overrides(chamadas):
    deploys = [c for c in chamadas if c[:2] == ["cloudformation", "deploy"]]
    assert len(deploys) == 1
    return set(deploys[0][deploys[0].index("--parameter-overrides") + 1 :])


def _envios_ao_site(chamadas):
    return [
        c
        for c in chamadas
        if c[:2] == ["s3", "sync"] or (c[:2] == ["s3", "cp"] and "config.js" in " ".join(c))
    ]


def test_padrao_mantem_site_e_varredura(projeto):
    proc, chamadas = _rodar(projeto, com_site=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert {"CriarSite=true", "VarreduraAtiva=true"} <= _overrides(chamadas)
    assert len(_envios_ao_site(chamadas)) == 2
    assert "Site:       http://site.exemplo" in proc.stdout


def test_sem_site_e_sem_varredura(projeto):
    proc, chamadas = _rodar(projeto, com_site=False, SITE="0", VARREDURA="0")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert {"CriarSite=false", "VarreduraAtiva=false"} <= _overrides(chamadas)
    assert _envios_ao_site(chamadas) == []

    site_local = projeto[0] / "build" / "site"
    assert (site_local / "comprador.html").exists()
    assert (site_local / "funcionario.html").exists()
    assert (site_local / "config.js").read_text() == f'window.SEBO_API = "{API_URL}";\n'
    # file:// manda "Origin: null", que o CORS do API Gateway não aceita: servir via localhost.
    assert "python3 -m http.server 8000 -d build/site" in proc.stdout
    assert "http://localhost:8000/comprador.html" in proc.stdout


def test_mostra_o_modo_antes_de_implantar(projeto):
    proc, _ = _rodar(projeto, com_site=False, SITE="0", VARREDURA="1")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "site público: NÃO" in proc.stdout
    assert "varredura de expiração: LIGADA" in proc.stdout


@pytest.mark.parametrize("variaveis", [{"SITE": "sim"}, {"VARREDURA": "2"}])
def test_valor_invalido_aborta_antes_de_chamar_a_aws(projeto, variaveis):
    proc, chamadas = _rodar(projeto, com_site=True, **variaveis)
    assert proc.returncode != 0
    assert chamadas == []
