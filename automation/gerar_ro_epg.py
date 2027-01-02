#!/usr/bin/env python3
"""Guia ro rearrumado para leitores em fluxo.

Lê o guia ro combinado do i.mjh.nz, declarado no cabeçalho da
lista ro do BuddyChewChew, e publica um guia com todos os canais
primeiro e os programas depois, forma que o TiviMate lê bem. O
guia de origem vem intercalado, com o primeiro programa depois de
1 só canal e os restantes canais depois do primeiro programa, e
produz guia vazio na importação em fluxo. Elementos de canal e de
programa copiados da fonte, com identificadores, resumos e
categorias intactos. Sem programas inventados.

Perante falha da fonte, a versão anterior publicada fica mantida e
a razão fica registada no estado. Perante queda de cobertura acima
de 40 por cento face à versão anterior, a versão anterior fica
publicada.
"""
import copy
import gzip
import json
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import threading as _threading_pedidos
import time as _time_pedidos
_CADEADO_PEDIDOS = _threading_pedidos.Lock()
_ULTIMO_PEDIDO = [0.0]
INTERVALO_PEDIDOS = 0.5

def _esperar_vez():
    """Espaca os pedidos para nao bater no limite do servidor."""
    with _CADEADO_PEDIDOS:
        agora = _time_pedidos.monotonic()
        espera = _ULTIMO_PEDIDO[0] + INTERVALO_PEDIDOS - agora
        if espera > 0:
            _time_pedidos.sleep(espera)
        _ULTIMO_PEDIDO[0] = _time_pedidos.monotonic()

def _urlopen_espacado(*args, **kwargs):
    _esperar_vez()
    return urllib.request.urlopen(*args, **kwargs)


BASE = Path(__file__).resolve().parent.parent
FICHEIRO = "ro-epg.xml.gz"
ESTADO = "estado-ro-guia.json"
FONTE = "https://i.mjh.nz/Roku/all.xml.gz"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36")


def get(url, timeout=300):
    ultimo = None
    for tentativa in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with _urlopen_espacado(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            ultimo = e
            time.sleep(2 * (tentativa + 1))
    raise ultimo


def ler_guia(bruto_gz):
    """Devolve (canais, programas): canais {id: elemento}, programas
    {id: [elementos]} com os elementos XML copiados da fonte."""
    root = ET.fromstring(gzip.decompress(bruto_gz))
    canais = {}
    programas = {}
    for c in root.findall("channel"):
        cid = c.get("id") or ""
        if cid and cid not in canais:
            canais[cid] = copy.deepcopy(c)
    for p in root.findall("programme"):
        cid = p.get("channel") or ""
        if cid in canais:
            copia = copy.deepcopy(p)
            for icone in copia.findall("icon"):
                copia.remove(icone)
            programas.setdefault(cid, []).append(copia)
    return canais, programas


def ler_anterior():
    p = BASE / FICHEIRO
    if not p.exists():
        return {}, {}
    try:
        return ler_guia(p.read_bytes())
    except Exception:
        return {}, {}


def montar(canais, programas):
    tv = ET.Element("tv", {
        "generator-info-name": "listas-portugal",
        "generator-info-url": "https://github.com/riverpso/listas-portugal",
    })
    for cid in canais:
        tv.append(canais[cid])
    total = 0
    for cid in canais:
        progs = sorted(programas.get(cid, []),
                       key=lambda p: p.get("start") or "")
        for p in progs:
            tv.append(p)
            total += 1
    xml = ET.tostring(tv, encoding="utf-8", xml_declaration=True)
    return xml, total


def contar_resumos(programas):
    presentes = vazios = espacos = sem_elemento = 0
    categorias = 0
    titulos_vazios = 0
    for progs in programas.values():
        for p in progs:
            d = p.find("desc")
            if d is None:
                sem_elemento += 1
            elif d.text is None or d.text == "":
                vazios += 1
            elif d.text.strip() == "":
                espacos += 1
            else:
                presentes += 1
            if p.find("category") is not None:
                categorias += 1
            t = p.find("title")
            if t is None or not (t.text or "").strip():
                titulos_vazios += 1
    return {"presentes": presentes, "vazios": vazios,
            "so_espacos": espacos, "sem_elemento": sem_elemento,
            "com_categoria": categorias, "titulos_vazios": titulos_vazios}


def main():
    estado = {"gerado_em_utc": datetime.now(timezone.utc).isoformat(),
              "fonte": FONTE, "estado": "ok"}
    canais_ant, programas_ant = ler_anterior()
    estado["canais_anterior"] = len(canais_ant)

    try:
        canais, programas = ler_guia(get(FONTE))
        if not canais:
            raise ValueError("guia sem canais")
    except Exception as e:
        razao = f"{type(e).__name__}: {e}"
        estado["estado"] = "falha_mantido_anterior"
        estado["razao"] = razao
        estado["canais"] = len(canais_ant)
        estado["programas"] = sum(len(v) for v in programas_ant.values())
        estado["resumos"] = contar_resumos(programas_ant)
        (BASE / ESTADO).write_text(
            json.dumps(estado, ensure_ascii=False, indent=1) + "\n",
            encoding="utf-8")
        print(f"roku: FALHA {razao}; versão anterior mantida",
              file=sys.stderr)
        if not (BASE / FICHEIRO).exists():
            print("ERRO: sem guia Roku publicado", file=sys.stderr)
            return 1
        return 0

    estado["canais"] = len(canais)
    estado["resumos"] = contar_resumos(programas)

    if canais_ant and len(canais) < 0.6 * len(canais_ant):
        estado["estado"] = "mantido_queda"

    if estado["estado"] == "ok":
        xml, total = montar(canais, programas)
        (BASE / FICHEIRO).write_bytes(gzip.compress(xml))
        estado["programas"] = total
    else:
        estado["programas"] = sum(len(v) for v in programas.values())
        print(f"estado {estado['estado']}: versão anterior mantida",
              file=sys.stderr)

    (BASE / ESTADO).write_text(
        json.dumps(estado, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8")
    print(f"roku: {estado['canais']} canais, {estado['programas']} "
          f"programas, estado {estado['estado']}, "
          f"resumos {estado['resumos']}")

    if estado["estado"] != "ok" and not (BASE / FICHEIRO).exists():
        print("ERRO: sem guia Roku publicado", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
