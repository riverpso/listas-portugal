#!/usr/bin/env python3
"""Programas para radios da MPT sem programas no guia.

Correspondencias explicitas radio a radio, verificadas em
2026-12-27: identificador na lista -> lista ordenada de
(fonte XMLTV publica, identificador na fonte). So entram
radios com programas reais contados na fonte nessa data.
Sem correspondencia automatica por nome, sem programas
inventados e sem blocos genericos: o filtro de programas
reais e a resolucao de sobreposicoes sao os de
automation/epg_extra.py, sem o alterar.

Publico nao prova licenca de redistribuicao; a tabela do
pacote regista a fonte de cada radio para a decisao ficar
visivel. Horas XMLTV com fuso, fim depois do inicio,
duplicados exactos fora e sobreposicoes resolvidas para
zero em cada radio. Falha de leitura de uma fonte deixa a
radio sem programas, sem inventar e sem recusar a geracao.
"""
import copy
import gzip
import sys
import urllib.request
import xml.etree.ElementTree as ET

import epg_extra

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


UA = {"User-Agent": "Mozilla/5.0"}

EPG_UNICO = "https://raw.githubusercontent.com/riverpso/epg/main/epg.xml.gz"
EPGSHARE_UK1 = "https://epgshare01.online/epgshare01/epg_ripper_UK1.xml.gz"

# 17 radios prontas: mesma emissao, programas reais com
# titulos proprios contados em 2026-12-27, zero
# sobreposicoes na fonte.
CORRESPONDENCIAS_RADIOS = {
    # Portuguesas nacionais e universitaria.
    "radios-radio-rtp-antena-1-192.mpt": [(EPG_UNICO, "Antena.1.pt")],
    "radios-radio-rtp-antena-2-193.mpt": [(EPG_UNICO, "Antena.2.pt")],
    "radios-radio-rtp-antena-3-194.mpt": [(EPG_UNICO, "Antena.3.pt")],
    "radios-radio-m80-218.mpt": [(EPG_UNICO, "Radio.M80.pt")],
    "radios-radio-nova-era-222.mpt": [(EPG_UNICO, "Radio.Nova.Era.pt")],
    "radios-radio-rfm-229.mpt": [(EPG_UNICO, "Radio.RFM.pt")],
    "radios-radio-universitaria-de-coimbra-267.mpt": [
        (EPG_UNICO, "Radio.Universitaria.De.Coimbra.pt")],
    # Reino Unido: EPG unico primeiro, epgshare UK1 como
    # reserva com o mesmo identificador na fonte.
    "bbc-world-service.uk": [(EPG_UNICO, "BBC.World.Service.uk"),
                             (EPGSHARE_UK1, "BBC.WS.uk")],
    "capital.uk": [(EPG_UNICO, "Capital.uk"),
                   (EPGSHARE_UK1, "Capital.uk")],
    "capital-xtra.uk": [(EPG_UNICO, "Capital.XTRA.uk"),
                        (EPGSHARE_UK1, "Capital.XTRA.uk")],
    "heart.uk": [(EPG_UNICO, "Heart.uk"),
                 (EPGSHARE_UK1, "Heart.uk")],
    "classic-fm.uk": [(EPG_UNICO, "Classic.FM.uk"),
                      (EPGSHARE_UK1, "Classic.FM.uk")],
    "lbc.uk": [(EPG_UNICO, "LBC.uk"),
               (EPGSHARE_UK1, "LBC.uk")],
    "lbc-news.uk": [(EPG_UNICO, "LBC.News.uk"),
                    (EPGSHARE_UK1, "LBC.News.uk")],
    "virgin-radio.uk": [(EPG_UNICO, "Virgin.Radio.uk"),
                        (EPGSHARE_UK1, "Virgin.Radio.uk")],
    "radio-x.uk": [(EPG_UNICO, "Radio.X.uk"),
                   (EPGSHARE_UK1, "Radio.X.uk")],
    "smooth-radio.uk": [(EPG_UNICO, "Smooth.uk"),
                        (EPGSHARE_UK1, "Smooth.uk")],
}

# Condicionais com XMLTV e programas reais em 2026-12-27,
# ligados e assinalados no relatorio do pacote: variante
# regional ou titulos fracos ainda por provar.
CORRESPONDENCIAS_RADIOS_CONDICIONAIS = {
    # Variante regional West Sussex da rede nacional.
    "greatest-hits-radio.uk": [
        (EPG_UNICO, "Greatest.Hits.Radio.(West.Sussex).uk"),
        (EPGSHARE_UK1, "Greatest.Hits.Radio.(West.Sussex).uk")],
    # Titulos fracos: varios programas so com a hora.
    "radios-radio-sines-264.mpt": [(EPG_UNICO, "Radio.Sines.pt")],
    # Emissao de Sao Paulo da rede; a lista traz a do Rio.
    "bandnews-fm-rio.br": [(EPG_UNICO, "BandNews.br")],
}

_cache = {}


def _ler_fonte_fluxo(url, ids):
    """Le XMLTV em fluxo, guardando so os canais pedidos.

    Nao carrega o ficheiro inteiro descomprimido em memoria,
    ao contrario da leitura generica de epg_extra.
    """
    chave = (url, frozenset(ids))
    if chave in _cache:
        return _cache[chave]
    ultimo_erro = None
    for tentativa in range(3):
        try:
            req = urllib.request.Request(url, headers=UA)
            with _urlopen_espacado(req, timeout=180) as resposta:
                fluxo = resposta
                if url.endswith(".gz"):
                    fluxo = gzip.GzipFile(fileobj=resposta)
                por_canal = {}
                for _evento, elemento in ET.iterparse(
                        fluxo, events=("end",)):
                    if elemento.tag == "programme":
                        canal = elemento.get("channel") or ""
                        if canal in ids:
                            por_canal.setdefault(canal, []).append(
                                copy.deepcopy(elemento))
                        elemento.clear()
                    elif elemento.tag == "channel":
                        elemento.clear()
            _cache[chave] = por_canal
            return por_canal
        except Exception as erro:  # tenta outra vez
            ultimo_erro = erro
            import time
            time.sleep(3 * (tentativa + 1))
    raise ultimo_erro


def programas_radios(ids_sem_programas, nomes=None,
                     incluir_condicionais=True):
    """Programas das radios por identificador da lista.

    So para radios sem programas no guia proprio. Devolve
    (dict id -> [elementos programme], estado por radio).
    Sem traducao: a MPT nao traduz. Falha de fonte deixa a
    radio sem programas, sem inventar.
    """
    nomes = nomes or {}
    tabela = dict(CORRESPONDENCIAS_RADIOS)
    if incluir_condicionais:
        tabela.update(CORRESPONDENCIAS_RADIOS_CONDICIONAIS)
    ids_por_url = {}
    for canal_id in ids_sem_programas:
        for url, id_fonte in tabela.get(canal_id, []):
            ids_por_url.setdefault(url, set()).add(id_fonte)
    resultado = {}
    estado = {}
    for canal_id in ids_sem_programas:
        fontes = tabela.get(canal_id)
        if not fontes:
            continue
        for url, id_fonte in fontes:
            try:
                candidatos = _ler_fonte_fluxo(
                    url, ids_por_url.get(url, set())).get(id_fonte, [])
            except Exception as erro:
                estado[canal_id] = {
                    "fonte": url, "id_fonte": id_fonte,
                    "erro": f"{type(erro).__name__}: {erro}"[:200]}
                print(f"epg radios {canal_id} sem leitura: {erro}",
                      file=sys.stderr)
                continue
            reais = epg_extra._reais(candidatos,
                                     nomes.get(canal_id, ""))
            if not reais:
                continue
            copias = []
            for programa in reais:
                copia = copy.deepcopy(programa)
                copia.set("channel", canal_id)
                for icone in copia.findall("icon"):
                    copia.remove(icone)
                copias.append(copia)
            copias, removidos = epg_extra.resolver_sobreposicoes(copias)
            if not copias:
                continue
            resultado[canal_id] = copias
            estado[canal_id] = {
                "fonte": url, "id_fonte": id_fonte,
                "programas": len(copias),
                "sobreposicoes_removidas": removidos,
                "condicional": canal_id
                in CORRESPONDENCIAS_RADIOS_CONDICIONAIS}
            break
    return resultado, estado
