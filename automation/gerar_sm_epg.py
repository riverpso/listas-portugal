#!/usr/bin/env python3
"""Guia sm com canais de Portugal e do Brasil, branco e cores.

Portugal primeiro, do registo automation/streams-sm-pt.json.
Brasil depois, da fonte brasileira em automation/smbr.py. Cada canal
entra duas vezes: entrada branca com o identificador da lista, nome
visível normal e logótipo branco do campo logo, para casamento
automático com a lista canais-sm; e entrada repetida a cores com
identificador terminado em .cor, nome visível seguido de (Color) e
logótipo a cores do campo logo_cor, para escolha manual no TiviMate.
Programas das duas entradas são os mesmos, do guia rk do mesmo fluxo
(gizmo pt) remapeados para cada identificador; canal sem fonte de
programas entra só com os elementos channel, registado. Canais
primeiro e programas depois, forma que o TiviMate lê bem. Sem
programas inventados.

Perante fonte sem programas para um canal com fonte, os programas da
versão anterior publicada ficam mantidos nas duas entradas e a razão
fica registada. Perante registo vazio, a versão anterior fica
publicada.
"""
import copy
import gzip
import json
import re
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
FICHEIRO = "sm-epg.xml.gz"
ESTADO = "estado-sm-guia.json"
MARCAS = [
    "rakuten tv", "samsung tv plus", "samsung tv", "lg channels",
    "roku channel", "roku", "rakuten", "samsung", "soul tv", "soultv",
    "distro tv", "distrotv",
]


def limpar_nome(nome):
    """Tira marcas dos nomes visíveis, no início e no fim, com
    separadores. Mesma regra de gerar_listas_servicos.py, para o nome
    branco e o nome a cores ficarem iguais fora o (Color)."""
    n = nome.strip()
    sep = r"[-\u2013\u2014:\u00b7|]"
    mudou = True
    while mudou:
        mudou = False
        for marca in MARCAS:
            m = re.escape(marca)
            padrao_fim = re.compile(rf"\s*{sep}\s*{m}\s*$", re.I)
            padrao_fim2 = re.compile(rf"\s+{m}\s*$", re.I)
            padrao_ini = re.compile(rf"^{m}\s*{sep}\s*", re.I)
            padrao_ini2 = re.compile(rf"^{m}\s+", re.I)
            for padrao in (padrao_fim, padrao_fim2, padrao_ini, padrao_ini2):
                novo_n = padrao.sub("", n)
                if novo_n != n:
                    n = novo_n
                    mudou = True
                    break
            if mudou:
                break
    n = re.sub(r"\s+", " ", n).strip(" -\u2013\u2014:\u00b7|")
    if not n or n.lower() in ("channel", "tv", "canal"):
        return nome.strip()
    return n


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
            programas.setdefault(cid, []).append(copy.deepcopy(p))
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


def ler_registo_sm_pt():
    """Registo PT da lista sm (automation/streams-sm-pt.json)."""
    p = BASE / "automation" / "streams-sm-pt.json"
    if not p.exists():
        return {"canais": {}, "sem_entrega": []}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {"canais": {}, "sem_entrega": []}


def ler_programas_rk():
    """Programas do guia rk (gizmo pt) por id de canal."""
    p = Path("/tmp/rk-fonte.xml.gz")
    if not p.exists():
        return {}
    try:
        _canais, programas = ler_guia(p.read_bytes())
        return programas
    except Exception:
        return {}


def elemento_canal(cid, nome, logo):
    elem = ET.Element("channel", {"id": cid})
    dn = ET.SubElement(elem, "display-name", {"lang": "pt"})
    dn.text = nome
    if logo:
        ET.SubElement(elem, "icon", {"src": logo})
    return elem


def construir(programas_ant):
    """Guia só PT: entrada branca e entrada a cores por canal."""
    registo = ler_registo_sm_pt()
    programas_rk = ler_programas_rk()
    pt = {"canais": 0, "entradas": 0, "com_programas": 0,
          "sem_programas": [], "programas": 0, "programas_entradas": 0,
          "mantidos_anterior": [],
          "sem_entrega": registo.get("sem_entrega", []),
          "fonte": "rk temporario (gizmo pt, mesmo fluxo)"}
    canais = {}
    programas = {}
    canais_sm = registo.get("canais", {})
    for tvg_id, dados in sorted(
            canais_sm.items(), key=lambda kv: kv[1].get("numero", 0)):
        nome = limpar_nome(dados.get("nome", tvg_id))
        id_cor = tvg_id + ".cor"
        canais[tvg_id] = elemento_canal(tvg_id, nome, dados.get("logo"))
        canais[id_cor] = elemento_canal(
            id_cor, nome + " (Color)",
            dados.get("logo_cor") or dados.get("logo"))
        pt["canais"] += 1
        pt["entradas"] += 2
        fonte = dados.get("fonte_epg")
        base = []
        if fonte:
            base = programas_rk.get(fonte, [])
            if not base and programas_ant.get(tvg_id):
                base = programas_ant[tvg_id]
                pt["mantidos_anterior"].append(
                    {"tvg_id": tvg_id, "fonte_epg": fonte,
                     "razao": "fonte sem programas nesta geracao"})
        for cid in (tvg_id, id_cor):
            progs = []
            for p in base:
                novo = copy.deepcopy(p)
                novo.set("channel", cid)
                progs.append(novo)
            programas[cid] = progs
            pt["programas_entradas"] += len(progs)
        if base:
            pt["com_programas"] += 1
            pt["programas"] += len(base)
        else:
            pt["sem_programas"].append(
                {"tvg_id": tvg_id, "nome": dados.get("nome", tvg_id),
                 "fonte_epg": fonte})
    br = construir_br(canais, programas)
    return canais, programas, pt, br


def construir_br(canais, programas):
    """Entradas brasileiras branca e Color, depois de Portugal.

    Logotipos gerados para logos-smbr e logos-smbr-cor, quadrado
    transparente de 512 por 512, branco em silhueta e cores
    originais. Programas da fonte de guia brasileira por nome.
    Canal sem logotipo ou sem programas fica registado, sem
    inventar nada. A poda final deixa so canais da lista sm.
    """
    import sys as _sys
    _sys.path.insert(0, str(BASE / "automation"))
    import smbr
    br = {"canais": 0, "entradas": 0, "com_programas": 0,
          "sem_programas": [], "programas": 0,
          "programas_entradas": 0, "sem_logo": [], "por_grupo": {}}
    try:
        _entradas, canais_br = smbr.ler_canais()
    except Exception as e:
        br["erro_fonte"] = str(e)[:200]
        return br
    nomes_pt = {smbr.norm((c.findtext("display-name") or ""))
                for c in canais.values()
                if not (c.get("id") or "").endswith(".cor")}
    logos = smbr.indice_logos()
    programas_fonte = smbr.programas_fonte()
    for canal in canais_br:
        if smbr.norm(canal["nome"]) in nomes_pt:
            continue
        nome = limpar_nome(canal["nome"])
        cid = canal["tvg_id"]
        id_cor = cid + ".cor"
        logo_branco = ""
        logo_cor = ""
        caminho_b = BASE / "logos-smbr" / f"{canal['slug']}.png"
        caminho_c = BASE / "logos-smbr-cor" / f"{canal['slug']}.png"
        if caminho_b.exists() and caminho_c.exists():
            logo_branco = f"{smbr.RAW}/logos-smbr/{canal['slug']}.png"
            logo_cor = f"{smbr.RAW}/logos-smbr-cor/{canal['slug']}.png"
        else:
            fonte_logo = logos.get(smbr.norm(canal["nome"]), "")
            if fonte_logo:
                try:
                    estado_l, bruto = smbr.get(fonte_logo, timeout=25)
                    if estado_l == 200 and len(bruto) > 100:
                        branco, cor = smbr.preparar_logo(bruto)
                        caminho_b.parent.mkdir(parents=True, exist_ok=True)
                        caminho_c.parent.mkdir(parents=True, exist_ok=True)
                        branco.save(caminho_b, "PNG", optimize=True)
                        cor.save(caminho_c, "PNG", optimize=True)
                        logo_branco = (f"{smbr.RAW}/logos-smbr/"
                                       f"{canal['slug']}.png")
                        logo_cor = (f"{smbr.RAW}/logos-smbr-cor/"
                                    f"{canal['slug']}.png")
                except Exception:
                    pass
        if not logo_branco:
            br["sem_logo"].append(canal["nome"])
        canais[cid] = elemento_canal(cid, nome, logo_branco)
        canais[id_cor] = elemento_canal(id_cor, nome + " (Color)",
                                        logo_cor or logo_branco)
        br["canais"] += 1
        br["entradas"] += 2
        br["por_grupo"][canal["grupo"]] = (
            br["por_grupo"].get(canal["grupo"], 0) + 1)
        base = programas_fonte.get(smbr.norm(canal["nome"]), [])
        for destino in (cid, id_cor):
            progs = []
            for prog in base:
                novo = ET.Element("programme", {
                    "start": prog.get("start") or "",
                    "stop": prog.get("stop") or "",
                    "channel": destino})
                for filho in prog:
                    if filho.tag in ("title", "sub-title", "desc",
                                     "category", "episode-num",
                                     "date", "rating"):
                        novo.append(copy.deepcopy(filho))
                progs.append(novo)
            programas[destino] = progs
            br["programas_entradas"] += len(progs)
        if base:
            br["com_programas"] += 1
            br["programas"] += len(base)
        else:
            br["sem_programas"].append(canal["nome"])
    return br


def contar_resumos(programas):
    presentes = vazios = espacos = sem_elemento = 0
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
    return {"presentes": presentes, "vazios": vazios,
            "so_espacos": espacos, "sem_elemento": sem_elemento}


def main():
    estado = {"gerado_em_utc": datetime.now(timezone.utc).isoformat(),
              "estado": "ok"}
    canais_ant, programas_ant = ler_anterior()
    estado["canais_anterior"] = len(canais_ant)

    canais, programas, pt, br = construir(programas_ant)
    estado["pt"] = pt
    estado["br"] = br
    estado["canais"] = len(canais)
    estado["resumos"] = contar_resumos(programas)
    print(f"pt: {pt['canais']} canais, {pt['entradas']} entradas, "
          f"{pt['com_programas']} com programas, "
          f"{pt['programas']} programas por entrada branca")

    if not canais:
        estado["estado"] = "sem_canais"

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
    print(f"sm: {estado['canais']} entradas, {estado['programas']} "
          f"programas, estado {estado['estado']}, "
          f"resumos {estado['resumos']}")

    if estado["estado"] != "ok" and not (BASE / FICHEIRO).exists():
        print("ERRO: sem guia sm publicado", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
