#!/usr/bin/env python3
"""Extrai logotipos LG e Soul embutidos em texto.

Le automation/logos-embutidos.txt, zip comprimido em base85, e
escreve os PNG em logos, logos/sl-branco e logos/sl-cor. Nao apaga
nada. Caminhos fora dessas pastas sao recusados.
"""
import base64
import hashlib
import io
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
FICHEIRO = BASE / "automation" / "logos-embutidos.txt"


def extrair_logos():
    linhas = [l.strip() for l in FICHEIRO.read_text(encoding="ascii").splitlines()
              if l.strip() and not l.startswith("# ")]
    dados = base64.b85decode("".join(linhas).encode("ascii"))
    contagem = {"logos": 0, "sl-branco": 0, "sl-cor": 0, "logos-smbr": 0, "logos-smbr-cor": 0, "logos-lugobr": 0, "logos-lugobr-cor": 0}
    with zipfile.ZipFile(io.BytesIO(dados)) as z:
        for nome in z.namelist():
            partes = Path(nome).parts
            if nome.startswith("/") or ".." in partes or not nome.endswith(".png"):
                raise ValueError(f"caminho recusado: {nome}")
            if len(partes) == 2 and partes[0] == "logos":
                chave = "logos"
            elif len(partes) == 3 and partes[:2] == ("logos", "sl-branco"):
                chave = "sl-branco"
            elif len(partes) == 3 and partes[:2] == ("logos", "sl-cor"):
                chave = "sl-cor"
            elif len(partes) == 2 and partes[0] in (
                    "logos-smbr", "logos-smbr-cor",
                    "logos-lugobr", "logos-lugobr-cor"):
                chave = partes[0]
            else:
                raise ValueError(f"caminho recusado: {nome}")
            destino = BASE / nome
            destino.parent.mkdir(parents=True, exist_ok=True)
            destino.write_bytes(z.read(nome))
            contagem[chave] += 1
    esperado = {'logos': 24, 'sl-branco': 77, 'sl-cor': 77, 'logos-smbr': 80, 'logos-smbr-cor': 80, 'logos-lugobr': 190, 'logos-lugobr-cor': 190}
    if contagem != esperado:
        raise ValueError(f"logotipos embutidos: {contagem} esperado {esperado}")
    return contagem


if __name__ == "__main__":
    print("logotipos extraidos:", extrair_logos())
