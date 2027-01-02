#!/usr/bin/env python3
"""Guia plt rearrumado para leitores em fluxo.

Lê os guias plt por país do i.mjh.nz e publica um guia único
com todos os canais primeiro e os programas depois, forma que o
TiviMate lê bem. O guia combinado de origem, PlutoTV all, vem
intercalado, com canais depois do primeiro programa, e produz guia
vazio parcial na importação em fluxo. Identificadores, resumos e
categorias da fonte ficam intactos. Sem programas inventados.

Perante identificador repetido entre países, fica uma só definição
de canal, a primeira lida, com união dos programas de todos os
países sem duplicados de horário: programa duplicado é o que repete
início, fim e título no mesmo canal. A regra fica registada no
estado.

Perante falha de um país, os canais e programas desse país da
versão anterior publicada ficam mantidos e a razão fica registada
no estado. Perante queda de cobertura acima de 40 por cento face à
versão anterior, a versão anterior fica publicada.

Recolha de recurso da API oficial de linhas de tempo da plt:
perante canal presente na lista directa plt do BuddyChewChew e
ausente ou sem programas nos guias por país do i.mjh.nz, as linhas
de tempo entram da API oficial com sessão da região do canal,
início às 00h00 UTC do dia menos 12 horas e duração de 2880
minutos. Blocos de reserva com descrição no info available ou
episódio 0 ficam fora dos programas publicados. Canal sem
programas reais mantém elemento channel sem preenchimento de
outra plataforma. Perante falha da API oficial, a versão anterior
do canal fica mantida com razão registada, sem recusa de
publicação. O registo por canal fica em estado-plt.json.
"""
import copy
import gzip
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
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
FICHEIRO = "plt-epg.xml.gz"
ESTADO = "estado-plt.json"
ESTADO_LOGOS = "estado-plt-logos.json"
URL_LOGOS = ("https://raw.githubusercontent.com/riverpso/"
             "listas-portugal/main/logos-plt/")
PAISES = ["es", "br", "us", "gb", "fr", "de", "it", "ca", "mx",
          "ar", "dk", "no", "se"]
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36")
LISTA_DIRETA = ("https://raw.githubusercontent.com/BuddyChewChew/"
                "pluto/main/pluto_all.m3u")
# código de região: endereço X-Forwarded-For da região
REGIOES_XFF = {
    "us": "185.236.200.172", "gb": "84.17.50.173",
    "es": "88.26.241.248", "fr": "176.31.84.249",
    "de": "217.94.184.66", "it": "131.114.130.239",
    "br": "177.192.255.38", "mx": "200.68.128.83",
    "ca": "192.206.151.131", "ar": "168.226.232.228",
    "dk": "192.36.27.7", "no": "78.26.38.103",
    "se": "185.6.8.2",
}
# group-title da lista directa: código de região da sessão.
# Chile partilha identificadores com o Canadá na lista e usa a
# sessão canadiana na recolha de recurso.
GRUPO_REGIAO = {
    "United States": "us", "United Kingdom": "gb", "Spain": "es",
    "France": "fr", "Germany": "de", "Italy": "it", "Brazil": "br",
    "Mexico": "mx", "Canada": "ca", "Chile": "ca",
    "Argentina": "ar", "Denmark": "dk", "Norway": "no",
    "Sweden": "se",
}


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


def chave_programa(p):
    titulo = p.findtext("title") or ""
    return (p.get("start") or "", p.get("stop") or "", titulo)


def aplicar_logos_tratados(canais):
    """Icon tratado limpo quando existe, original nos falhados."""
    caminho = BASE / ESTADO_LOGOS
    if not caminho.exists():
        return 0
    try:
        registos = json.loads(
            caminho.read_text(encoding="utf-8")).get("canais", {})
    except Exception:
        return 0
    aplicados = 0
    for cid, elem in canais.items():
        registo = registos.get(cid, {})
        if registo.get("estado") not in ("limpo", "sem_marca"):
            continue
        if not (BASE / "logos-plt" / f"{cid}.png").exists():
            continue
        icon = elem.find("icon")
        if icon is None:
            icon = ET.SubElement(elem, "icon", {})
        icon.set("src", URL_LOGOS + f"{cid}.png")
        aplicados += 1
    return aplicados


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


def pedir_json(url, cabecalhos, params=None, timeout=60):
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    ultimo = None
    for tentativa in range(2):
        try:
            req = urllib.request.Request(url, headers=cabecalhos)
            with _urlopen_espacado(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            ultimo = e
            time.sleep(3 * (tentativa + 1))
    raise ultimo


def cabecalhos_pluto(codigo, token=""):
    cab = {"User-Agent": UA, "Accept": "*/*",
           "Accept-Language": "en-US,en;q=0.9",
           "Origin": "https://pluto.tv", "Referer": "https://pluto.tv/",
           "X-Forwarded-For": REGIOES_XFF[codigo]}
    if token:
        cab["Authorization"] = f"Bearer {token}"
    return cab


def sessao_pluto(codigo):
    params = {"appName": "web", "appVersion": "8.1.0",
              "deviceVersion": "133.0.0", "deviceModel": "web",
              "deviceMake": "chrome", "deviceType": "web",
              "clientID": str(uuid.uuid4()),
              "clientModelNumber": "1.0.0", "serverSideAds": "false",
              "architecture": "x86_64", "buildVersion": "1.0.0",
              "drmCapabilities": "widevine:L3"}
    dados = pedir_json("https://boot.pluto.tv/v4/start",
                       cabecalhos_pluto(codigo), params)
    token = dados.get("sessionToken", "")
    if not token:
        raise RuntimeError("sessão sem token")
    return token


def icones_regiao(codigo, token):
    """Devolve {id: (nome, colorLogoPNG)} da API de canais. Falha
    devolve dicionário vazio: o ícone da lista directa cobre."""
    try:
        dados = pedir_json(
            "https://service-channels.clusters.pluto.tv"
            "/v2/guide/channels",
            cabecalhos_pluto(codigo, token), {"limit": "1000"})
    except Exception:
        return {}
    icones = {}
    for canal in dados.get("data", []):
        cid = str(canal.get("id") or "")
        if not cid:
            continue
        logo = ""
        for imagem in canal.get("images", []):
            if imagem.get("type") == "colorLogoPNG":
                logo = imagem.get("url", "")
                break
        icones[cid] = (canal.get("name", ""), logo)
    return icones


def ler_lista_direta():
    """Devolve {id: (região, nome, logótipo)} da lista directa,
    primeira ocorrência por identificador."""
    texto = get(LISTA_DIRETA, timeout=120).decode("utf-8", "replace")
    canais_lista = {}
    padrao = re.compile(
        r'#EXTINF:-1 tvg-id="([^"]+)"'
        r'(?: tvg-logo="([^"]*)")?'
        r'[^,]*group-title="([^"]*)",([^\n]*)')
    for m in padrao.finditer(texto):
        cid = m.group(1)
        if cid in canais_lista:
            continue
        regiao = GRUPO_REGIAO.get(m.group(3), "")
        canais_lista[cid] = (regiao, m.group(4).strip(),
                             m.group(2) or "")
    return canais_lista


def formato_xmltv(iso):
    dt = datetime.strptime(iso, "%Y-%m-%dT%H:%M:%S.%fZ")
    return dt.strftime("%Y%m%d%H%M%S") + " +0000"


def linhas_para_programas(cid, linhas):
    programas = []
    reservas = 0
    for linha in linhas:
        ep = linha.get("episode") or {}
        descricao = ep.get("description") or ""
        numero = ep.get("number")
        if descricao == "no info available" or numero == 0:
            reservas += 1
            continue
        try:
            inicio = formato_xmltv(linha["start"])
            fim = formato_xmltv(linha["stop"])
        except Exception:
            reservas += 1
            continue
        p = ET.Element("programme", {"channel": cid, "start": inicio,
                                     "stop": fim})
        serie = (ep.get("series") or {}).get("name") or ""
        titulo = serie or linha.get("title") or ""
        ET.SubElement(p, "title").text = titulo
        nome_ep = ep.get("name") or ""
        if nome_ep:
            ET.SubElement(p, "sub-title").text = nome_ep
        if descricao:
            ET.SubElement(p, "desc").text = descricao
        genero = ep.get("genre") or ""
        subgenero = ep.get("subGenre") or ""
        if genero and genero != "no info available":
            ET.SubElement(p, "category").text = genero
        if (subgenero and subgenero != "no info available"
                and subgenero != genero):
            ET.SubElement(p, "category").text = subgenero
        temporada = ep.get("season")
        if isinstance(temporada, int) and isinstance(numero, int) \
                and temporada >= 1 and numero >= 1:
            ET.SubElement(p, "episode-num",
                          {"system": "onscreen"}).text = \
                f"S{temporada:02d}E{numero:02d}"
            ET.SubElement(p, "episode-num",
                          {"system": "xmltv_ns"}).text = \
                f"{temporada - 1}.{numero - 1}.0/1"
        programas.append(p)
    return programas, reservas


def elemento_canal(cid, nome, logo):
    c = ET.Element("channel", {"id": cid})
    ET.SubElement(c, "display-name").text = nome or cid
    if logo:
        ET.SubElement(c, "icon", {"src": logo})
    return c


def recolher_recurso(canais, programas, chaves, canais_ant,
                     programas_ant, estado):
    registo = {}
    try:
        canais_lista = ler_lista_direta()
    except Exception as e:
        estado["recurso_api"] = {
            "estado": "falha_lista",
            "razao": f"{type(e).__name__}: {e}"}
        print(f"recurso API: lista directa falhou: {e}",
              file=sys.stderr)
        return
    candidatos = {}
    for cid, (regiao, nome, logo) in canais_lista.items():
        if cid not in canais or not programas.get(cid):
            candidatos.setdefault(regiao, []).append((cid, nome, logo))
    total_candidatos = sum(len(v) for v in candidatos.values())
    estado["recurso_api_candidatos"] = total_candidatos
    if not total_candidatos:
        estado["recurso_api"] = registo
        return
    agora = datetime.now(timezone.utc)
    inicio = (agora.replace(hour=0, minute=0, second=0,
                            microsecond=0) - timedelta(hours=12))
    inicio_iso = inicio.strftime("%Y-%m-%dT%H:%M:%S.000Z")
    for regiao, lista_cand in sorted(candidatos.items()):
        if regiao not in REGIOES_XFF:
            for cid, nome, logo in lista_cand:
                if cid not in canais:
                    canais[cid] = elemento_canal(cid, nome, logo)
                    programas[cid] = []
                    chaves[cid] = set()
                registo[cid] = {"regiao": regiao or "desconhecida",
                                "fonte": "sem_regiao",
                                "programas": 0, "icone": logo}
            continue
        try:
            token = sessao_pluto(regiao)
        except Exception as e:
            razao = f"{type(e).__name__}: {e}"
            for cid, nome, logo in lista_cand:
                if cid not in canais:
                    if cid in canais_ant:
                        canais[cid] = canais_ant[cid]
                    else:
                        canais[cid] = elemento_canal(cid, nome, logo)
                    programas[cid] = list(programas_ant.get(cid, []))
                    chaves[cid] = {chave_programa(p)
                                   for p in programas[cid]}
                registo[cid] = {"regiao": regiao, "fonte": "falha",
                                "razao": razao,
                                "programas": len(programas.get(cid, [])),
                                "icone": logo}
            print(f"recurso API {regiao}: sessão falhou: {razao}",
                  file=sys.stderr)
            continue
        icones = icones_regiao(regiao, token)
        for cid, nome, logo in lista_cand:
            nome_api, logo_api = icones.get(cid, ("", ""))
            icone = logo_api or logo
            try:
                dados = pedir_json(
                    "https://service-channels.clusters.pluto.tv"
                    "/v2/guide/timelines",
                    cabecalhos_pluto(regiao, token),
                    {"start": inicio_iso, "duration": "2880",
                     "channelIds": cid})
                linhas = []
                for item in dados.get("data", []):
                    linhas.extend(item.get("timelines", []))
                novos, reservas = linhas_para_programas(cid, linhas)
            except Exception as e:
                razao = f"{type(e).__name__}: {e}"
                if cid not in canais:
                    if cid in canais_ant:
                        canais[cid] = canais_ant[cid]
                    else:
                        canais[cid] = elemento_canal(
                            cid, nome_api or nome, icone)
                    programas[cid] = list(programas_ant.get(cid, []))
                    chaves[cid] = {chave_programa(p)
                                   for p in programas[cid]}
                registo[cid] = {"regiao": regiao, "fonte": "falha",
                                "razao": razao,
                                "programas": len(programas.get(cid, [])),
                                "icone": icone}
                print(f"recurso API {cid}: FALHA {razao}",
                      file=sys.stderr)
                time.sleep(1)
                continue
            if cid not in canais:
                canais[cid] = elemento_canal(cid, nome_api or nome,
                                             icone)
                programas[cid] = []
                chaves[cid] = set()
            adicionados = 0
            for p in novos:
                k = chave_programa(p)
                if k in chaves[cid]:
                    continue
                chaves[cid].add(k)
                programas[cid].append(p)
                adicionados += 1
            registo[cid] = {"regiao": regiao,
                            "fonte": "api_oficial",
                            "programas": adicionados,
                            "reservas_excluidas": reservas,
                            "icone": icone}
            print(f"recurso API {cid} ({regiao}): {adicionados} "
                  f"programas, {reservas} reservas excluídas")
            time.sleep(1)
    estado["recurso_api"] = registo


def contar_resumos(programas):
    presentes = vazios = espacos = sem_elemento = 0
    categorias = 0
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
    return {"presentes": presentes, "vazios": vazios,
            "so_espacos": espacos, "sem_elemento": sem_elemento,
            "com_categoria": categorias}


def main():
    estado = {"gerado_em_utc": datetime.now(timezone.utc).isoformat(),
              "paises": {}, "estado": "ok",
              "regra_duplicados": ("uma só definição de canal, a "
                                   "primeira lida, com união dos "
                                   "programas sem duplicados de "
                                   "início, fim e título")}
    canais_ant, programas_ant = ler_anterior()
    estado["canais_anterior"] = len(canais_ant)

    estado_ant = {}
    p_estado = BASE / ESTADO
    if p_estado.exists():
        try:
            estado_ant = json.loads(p_estado.read_text(encoding="utf-8"))
        except Exception:
            estado_ant = {}
    ids_por_pais_ant = estado_ant.get("ids_por_pais", {})

    canais = {}
    programas = {}
    chaves = {}
    ids_por_pais = {}
    repetidos = 0
    programas_duplicados = 0
    for pais in PAISES:
        url = f"https://i.mjh.nz/PlutoTV/{pais}.xml.gz"
        try:
            c_pais, p_pais = ler_guia(get(url))
            if not c_pais:
                raise ValueError("guia sem canais")
        except Exception as e:
            razao = f"{type(e).__name__}: {e}"
            mantidos = 0
            for cid in ids_por_pais_ant.get(pais, []):
                if cid in canais_ant and cid not in canais:
                    canais[cid] = canais_ant[cid]
                    programas[cid] = list(programas_ant.get(cid, []))
                    chaves[cid] = {chave_programa(p)
                                   for p in programas[cid]}
                    mantidos += 1
                if cid in canais:
                    ids_por_pais.setdefault(pais, []).append(cid)
            estado["paises"][pais] = {"estado": "falha_mantido_anterior",
                                      "razao": razao,
                                      "canais_mantidos": mantidos}
            print(f"{pais}: FALHA {razao}; mantidos {mantidos}",
                  file=sys.stderr)
            time.sleep(1)
            continue
        novos = 0
        repetidos_pais = 0
        for cid, elem in c_pais.items():
            ids_por_pais.setdefault(pais, []).append(cid)
            if cid in canais:
                repetidos += 1
                repetidos_pais += 1
            else:
                canais[cid] = elem
                programas[cid] = []
                chaves[cid] = set()
                novos += 1
            for p in p_pais.get(cid, []):
                k = chave_programa(p)
                if k in chaves[cid]:
                    programas_duplicados += 1
                    continue
                chaves[cid].add(k)
                programas[cid].append(p)
        estado["paises"][pais] = {
            "estado": "ok",
            "canais_fonte": len(c_pais),
            "canais_novos": novos,
            "canais_repetidos": repetidos_pais,
            "programas": sum(len(p_pais.get(cid, [])) for cid in c_pais),
        }
        print(f"{pais}: {len(c_pais)} canais, {novos} novos, "
              f"{repetidos_pais} repetidos")
        time.sleep(1)

    recolher_recurso(canais, programas, chaves, canais_ant,
                     programas_ant, estado)

    estado["ids_por_pais"] = ids_por_pais
    estado["canais_repetidos"] = repetidos
    estado["programas_duplicados_ignorados"] = programas_duplicados
    estado["canais"] = len(canais)
    estado["resumos"] = contar_resumos(programas)

    if not canais:
        estado["estado"] = "sem_canais"
    elif canais_ant and len(canais) < 0.6 * len(canais_ant):
        estado["estado"] = "mantido_queda"

    if estado["estado"] == "ok":
        estado["icon_logos_tratados"] = aplicar_logos_tratados(canais)
        xml, total = montar(canais, programas)
        dados = gzip.compress(xml)
        (BASE / FICHEIRO).write_bytes(dados)
        estado["programas"] = total
    else:
        pass
        estado["programas"] = sum(len(v) for v in programas.values())
        print(f"estado {estado['estado']}: versão anterior mantida",
              file=sys.stderr)

    (BASE / ESTADO).write_text(
        json.dumps(estado, ensure_ascii=False, indent=1) + "\n",
        encoding="utf-8")
    print(f"pluto: {estado['canais']} canais, {estado['programas']} "
          f"programas, estado {estado['estado']}, "
          f"resumos {estado['resumos']}")

    if estado["estado"] != "ok" and not (BASE / FICHEIRO).exists():
        print("ERRO: sem guia Pluto publicado", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
