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
import html as html_mod
import gzip
import json
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / "automation"))
import logos_98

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


PLEX_URL = "https://i.mjh.nz/Plex/us.xml.gz"
PLEX_CANAIS = {"brat-tv": "Brat TV", "qwest-tv": "Qwest TV"}
PLEX_NOMES_EXTRA = {"Hard Knocks"}


def ler_programas_plex():
    """Programas da fonte Plex (i.mjh.nz) por nome de canal, para
    Brat TV e Qwest TV, sem fonte na grelha portuguesa. Decisao do
    Pedro em 2026-12-27. Falha de rede devolve vazio e os programas
    anteriores ficam mantidos pela regra geral."""
    canais = programas = None
    for _tentativa in range(3):
        try:
            pedido = urllib.request.Request(
                PLEX_URL, headers={"User-Agent": "listas-portugal"})
            with _urlopen_espacado(pedido, timeout=60) as resposta:
                bruto = resposta.read()
            canais, programas = ler_guia(bruto)
            break
        except Exception:
            continue
    if not canais:
        return {}
    por_nome = {}
    for cid, elem in canais.items():
        nome = (elem.findtext("display-name") or "").strip()
        if (nome in PLEX_CANAIS.values() or nome in PLEX_NOMES_EXTRA) \
                and programas.get(cid):
            por_nome.setdefault(nome, programas[cid])
    return por_nome


YH_URL = "https://www.ustvnow.com/channel/catchup/Young-Hollywood"
MESES = {m: i + 1 for i, m in enumerate(
    ["JANUARY", "FEBRUARY", "MARCH", "APRIL", "MAY", "JUNE", "JULY",
     "AUGUST", "SEPTEMBER", "OCTOBER", "NOVEMBER", "DECEMBER"])}


def ler_programas_young_hollywood():
    """Programas do Young Hollywood reconstruidos da grelha publica
    do USTVNow, decisao do Pedro em 2026-12-27. Titulos, horas UTC
    e resumos lidos da pagina, sem imagens por decisao do Pedro, sem inventar nada. Falha de
    rede ou de leitura devolve vazio e os programas anteriores ficam
    mantidos pela regra geral."""
    texto = None
    for _tentativa in range(3):
        try:
            pedido = urllib.request.Request(
                YH_URL, headers={"User-Agent": "Mozilla/5.0"})
            with _urlopen_espacado(pedido, timeout=60) as resposta:
                texto = resposta.read().decode("utf-8", "ignore")
            break
        except Exception:
            continue
    if not texto:
        return []
    padrao = re.compile(
        r'title="([^"]*)">\s*<img src="([^"]+)"[^>]*>.*?'
        r'<h1 class="category-prg-title-h1[^"]*"[^>]*>([^<]+)</h1>\s*'
        r'<h2 class="category-prg-title-h2">'
        r'(\d{1,2}:\d{2} [AP]M) - (\d{1,2}:\d{2} [AP]M) \(UTC\)</h2>\s*'
        r'<h3 class="category-prg-title-h3">(\d{1,2}) ([A-Z]+)</h3>',
        re.S)
    agora = datetime.now(timezone.utc)
    programas = []
    vistos = set()
    for desc, imagem, titulo, inicio, fim, dia, mes in padrao.findall(texto):
        mes_n = MESES.get(mes)
        if not mes_n:
            continue
        ano = agora.year
        if mes_n == 1 and agora.month == 12:
            ano += 1
        elif mes_n == 12 and agora.month == 1:
            ano -= 1
        try:
            comeco = datetime.strptime(
                f"{ano}-{mes_n:02d}-{int(dia):02d} {inicio}",
                "%Y-%m-%d %I:%M %p").replace(tzinfo=timezone.utc)
            termo = datetime.strptime(
                f"{ano}-{mes_n:02d}-{int(dia):02d} {fim}",
                "%Y-%m-%d %I:%M %p").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        if termo <= comeco:
            termo += timedelta(days=1)
        chave = (comeco, titulo.strip())
        if chave in vistos:
            continue
        vistos.add(chave)
        prog = ET.Element("programme", {
            "start": comeco.strftime("%Y%m%d%H%M%S +0000"),
            "stop": termo.strftime("%Y%m%d%H%M%S +0000"),
            "channel": "young-hollywood"})
        t = ET.SubElement(prog, "title", {"lang": "en"})
        t.text = html_mod.unescape(titulo.strip())
        if desc.strip():
            d = ET.SubElement(prog, "desc", {"lang": "en"})
            d.text = html_mod.unescape(desc.strip())
        programas.append(prog)
    programas.sort(key=lambda p: p.get("start") or "")
    return programas


def ler_programas_samsung_id(cid):
    """Programas de um canal da fonte Samsung todas as regioes."""
    for _tentativa in range(3):
        try:
            pedido = urllib.request.Request(
                "https://i.mjh.nz/SamsungTVPlus/all.xml.gz",
                headers={"User-Agent": "Mozilla/5.0"})
            with _urlopen_espacado(pedido, timeout=60) as resposta:
                bruto = resposta.read()
            _canais, programas = ler_guia(bruto)
            return programas.get(cid, [])
        except Exception:
            continue
    return []


def ler_programas_pluto_id(cid):
    """Programas de um canal da fonte Pluto TV Brasil."""
    for _tentativa in range(3):
        try:
            pedido = urllib.request.Request(
                "https://i.mjh.nz/PlutoTV/br.xml.gz",
                headers={"User-Agent": "Mozilla/5.0"})
            with _urlopen_espacado(pedido, timeout=60) as resposta:
                bruto = resposta.read()
            _canais, programas = ler_guia(bruto)
            return programas.get(cid, [])
        except Exception:
            continue
    return []


def ler_programas_real_madrid_uk():
    """Programas do Real Madrid TV da grelha Samsung do Reino Unido,
    decisao do Pedro em 2026-12-27: a entrega metida na lista sm e
    a da MPT, versao inglesa, por isso o EPG certo e o de UK.
    Falha de rede devolve vazio, sem inventar programas."""
    for _tentativa in range(3):
        try:
            pedido = urllib.request.Request(
                "https://i.mjh.nz/SamsungTVPlus/all.xml.gz",
                headers={"User-Agent": "Mozilla/5.0"})
            with _urlopen_espacado(pedido, timeout=60) as resposta:
                bruto = resposta.read()
            _canais, programas = ler_guia(bruto)
            return programas.get("GB3800010LT", [])
        except Exception:
            continue
    return []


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
    programas_plex = ler_programas_plex()
    programas_yh = ler_programas_young_hollywood()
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
        if not fonte and tvg_id in PLEX_CANAIS:
            base = programas_plex.get(PLEX_CANAIS[tvg_id], [])
            if base:
                fonte = "plex i.mjh.nz"
        if not fonte and tvg_id == "young-hollywood":
            base = programas_yh
            if base:
                fonte = "ustvnow grelha"
        if fonte and fonte not in ("plex i.mjh.nz", "ustvnow grelha"):
            base = programas_rk.get(fonte, [])
        if fonte:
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
        canais_br = [c for c in canais_br
                     if c["nome"] != "Adrenalina Pura TV Halloween"]
    except Exception as e:
        br["erro_fonte"] = str(e)[:200]
        return br
    # Cine Familia entra por decisao do Pedro em 2026-12-27, fora
    # da fonte Samsung. EPG Pluto TV Brasil Cine Familia.
    canais_br = list(canais_br) + [{
        "nome": "Cine Família", "tvg_id": "cine-familia",
        "slug": "cine-familia", "grupo": "Filmes"},
        {"nome": "Ação Total TV", "tvg_id": "acao-total-tv",
         "slug": "acao-total-tv", "grupo": "Filmes"},
        {"nome": "Film Plus Action", "tvg_id": "film-plus-action",
         "slug": "film-plus-action", "grupo": "Filmes"},
        {"nome": "Film Plus Emotion", "tvg_id": "film-plus-emotion",
         "slug": "film-plus-emotion", "grupo": "Filmes"},
        {"nome": "Film Plus Shorts", "tvg_id": "film-plus-shorts",
         "slug": "film-plus-shorts", "grupo": "Filmes"},
        {"nome": "Film Plus Family", "tvg_id": "film-plus-family",
         "slug": "film-plus-family", "grupo": "Filmes"},
        {"nome": "Netmovies", "tvg_id": "netmovies",
         "slug": "netmovies", "grupo": "Filmes"},
        {"nome": "Jesus", "tvg_id": "jesus",
         "slug": "jesus", "grupo": "Filmes"},
        {"nome": "Booh!", "tvg_id": "booh",
         "slug": "booh", "grupo": "Filmes"},
        {"nome": "Os Arquivos do FBI",
         "tvg_id": "os-arquivos-do-fbi",
         "slug": "os-arquivos-do-fbi", "grupo": "Filmes"},
        {"nome": "Assombrações", "tvg_id": "assombracoes",
         "slug": "assombracoes", "grupo": "Filmes"},
        {"nome": "Medo TV", "tvg_id": "medo-tv",
         "slug": "medo-tv", "grupo": "Filmes"},
        {"nome": "FIFA+ Brasil", "tvg_id": "fifa-plus-brasil",
         "slug": "fifa-plus-brasil", "grupo": "Desporto"},
        {"nome": "GLORY Kickboxing Brasil",
         "tvg_id": "glory-kickboxing-brasil",
         "slug": "glory-kickboxing-brasil",
         "grupo": "Desporto"},
        {"nome": "Red Bull TV Brasil",
         "tvg_id": "red-bull-tv-brasil",
         "slug": "red-bull-tv-brasil",
         "grupo": "Desporto"}]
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
        par98 = logos_98.urls("samsung", nome, cid)
        if par98:
            logo_branco, logo_cor = par98
        caminho_b = BASE / "logos-smbr" / f"{canal['slug']}.png"
        caminho_c = BASE / "logos-smbr-cor" / f"{canal['slug']}.png"
        if par98:
            pass
        elif caminho_b.exists() and caminho_c.exists():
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
        if canal["nome"] == "Real Madrid TV":
            # EPG de UK, a casar com a entrega inglesa da MPT.
            base_uk = ler_programas_real_madrid_uk()
            if base_uk:
                base = base_uk
        if canal["nome"] == "Cozy Vibes":
            # EPG ingles Samsung UK, decisao do Pedro em
            # 2026-12-27. A entrega e a de Espanha, mesma emissao.
            base_uk = ler_programas_samsung_id("GB1900004ZY")
            if base_uk:
                base = base_uk
        if canal["nome"] == "Cine Família":
            base_pluto = ler_programas_pluto_id(
                "5f171f032cd22e0007f17f3d")
            if base_pluto:
                base = base_pluto
        if canal["nome"] == "Adrenalina Pura TV":
            # EPG Pluto TV Brasil, a casar com a entrega Pluto
            # provada pelo Pedro em 2026-12-27.
            base_pluto = ler_programas_pluto_id(
                "61b790b985706b00072cb797")
            if base_pluto:
                base = base_pluto
        if canal["nome"] == "Car City Adventures":
            # EPG Samsung da Alemanha, a casar com a entrega
            # alemã provada pelo Pedro em 2026-12-27.
            base_de = ler_programas_samsung_id("DE2000004BG")
            if base_de:
                base = base_de
        if canal["nome"] == "Hard Knocks Fight Championship":
            # EPG Plex do Hard Knocks, a casar com a entrega inglesa.
            base_plex = ler_programas_plex().get("Hard Knocks", [])
            if base_plex:
                base = base_plex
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
