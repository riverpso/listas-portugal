#!/usr/bin/env python3
"""Programas extra para canais de televisao sem programas no guia.

Correspondencias explicitas canal a canal, verificadas em
2026-12-27: servico -> identificador na lista -> lista ordenada de
(fontes XMLTV publicas, identificador na fonte). A primeira fonte
com programas reais actuais ou futuros vence. Sem correspondencia
automatica por nome, sem programas inventados e sem blocos
genericos. Radios fora: so canais de televisao entram na tabela.

Publico nao prova licenca de redistribuicao das fontes
agregadoras; a tabela regista a fonte de cada canal para a
decisao ficar visivel. Horas XMLTV com fuso, fim depois do
inicio, duplicados exactos fora e sobreposicoes resolvidas
para zero em cada canal.
"""
import copy
import gzip
import lzma
import re
import sys
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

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

# Preenchido a partir da verificacao de 2026-12-27.
# 93 canais: 45 pronto e 48 condicional com XMLTV e
# programas reais em 2026-12-27. Condicional assinalado
# no relatorio do pacote, sincronia nao provada.
CORRESPONDENCIAS = {'lg': {'cnn-money-br': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/mpt-epg.xml.gz',
                          'CNNBrasil.br')]},
 'mpt': {'ABCNewsLive.us': [('https://epgshare01.online/epgshare01/epg_ripper_US2.xml.gz',
                             'ABC.News.Live.us2')],
         'AnimeTV.br': [('https://dearbulut.github.io/iptv/epg/br.xml.gz', 'AnimeTV.br')],
         'ArirangTv.kr': [('https://raw.githubusercontent.com/riverpso/epg/main/epg-orange.fr.xml.gz',
                           'ArirangTV.kr@SD')],
         'CGTNEspanol.cn': [('https://epgshare01.online/epgshare01/epg_ripper_ES1.xml.gz',
                             'CGTN.Español.es')],
         'Canal22.mx': [('https://epgshare01.online/epgshare01/epg_ripper_MX1.xml.gz',
                         'Canal.22.de.México.mx')],
         'CanalFutura.br': [('https://dearbulut.github.io/iptv/epg/br.xml.gz', 'CanalFutura.br')],
         'EBS1TV.kr': [('https://epgshare01.online/epgshare01/epg_ripper_KR1.xml.gz', 'EBS.kr')],
         'EBSEnglish.kr': [('https://epgshare01.online/epgshare01/epg_ripper_KR1.xml.gz',
                            'EBS.English.kr')],
         'EBSPlus1.kr': [('https://epgshare01.online/epgshare01/epg_ripper_KR1.xml.gz',
                          'EBS플러스1.kr')],
         'EBSPlus2.kr': [('https://epgshare01.online/epgshare01/epg_ripper_KR1.xml.gz',
                          'EBS플러스2.kr')],
         'ETB2.es': [('https://www.tdtchannels.com/epg/TV.xml.gz', 'ETB2.TV')],
         'FUELTV.at': [('https://raw.githubusercontent.com/limaalef/BrazilTVEPG/refs/heads/main/claro.xml',
                        'FUEL TV HD')],
         'FUELTV.at.157': [('https://raw.githubusercontent.com/LITUATUI/M3UPT/main/EPG/epg-m3upt.xml.gz',
                            'FUELTV.pt')],
         'FreeSpeechTV.us': [('https://epgshare01.online/epgshare01/epg_ripper_US2.xml.gz',
                              'Free.Speech.TV.us2')],
         'LA1.es': [('https://www.tdtchannels.com/epg/TV.xml.gz', 'La1.TV')],
         'LA2.es': [('https://www.tdtchannels.com/epg/TV.xml.gz', 'La2.TV')],
         'RakutenTVFamilyMovies.es': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/rk-epg.xml.gz',
                                       'family-rakuten-tv')],
         'RakutenTVTopMovies.es': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/rk-epg.xml.gz',
                                    'top-movies-rakuten-tv')],
         'RakutenViki.es': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/rk-epg.xml.gz',
                             'rakuten-viki-new')],
         'RealWild.us': [('https://epgshare01.online/epgshare01/epg_ripper_PLEX1.xml.gz',
                          'plex.tv.Real.Wild.plex')],
         'RedBullTV.at': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/rk-epg.xml.gz',
                           'red-bull-tv-eu-new')],
         'TVIFiccao.pt': [('https://raw.githubusercontent.com/riverpso/epg/main/epg-orange.fr.xml.gz',
                           'TVIFiccao.pt@SD')],
         'TVIInternacional.pt': [('https://epgshare01.online/epgshare01/epg_ripper_PT1.xml.gz',
                                  'TVI.Internacional.pt')],
         'TastemadeInternational.us': [('https://epgshare01.online/epgshare01/epg_ripper_US2.xml.gz',
                                        'Tastemade.us2')],
         'TraceAfrica.fr': [('https://epgshare01.online/epgshare01/epg_ripper_FR1.xml.gz',
                             'Trace.Africa.fr')],
         'TraceBrasil.fr': [('https://epgshare01.online/epgshare01/epg_ripper_PLEX1.xml.gz',
                             'plex.tv.TRACE.Brazuca.plex')],
         'TraceGospel.fr': [('https://epgshare01.online/epgshare01/epg_ripper_FR1.xml.gz',
                             'Trace.Gospel.fr')],
         'floracing-247.us': [('https://epgshare01.online/epgshare01/epg_ripper_US2.xml.gz',
                               'FloRacing.24/7.us2')],
         'myDeejay.it': [('https://raw.githubusercontent.com/LITUATUI/M3UPT/main/EPG/epg-m3upt.xml.gz',
                          'DeejayTV.it')],
         'myzen-tv.fr': [('https://epgshare01.online/epgshare01/epg_ripper_FR1.xml.gz',
                          'My.Zen.TV.fr')],
         'savoir.ca': [('https://epgshare01.online/epgshare01/epg_ripper_CA2.xml.gz',
                        'Savoir.média.ca2')],
         'tna-wrestling-channel.us': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/ro-epg.xml.gz',
                                       '6d8659091f745b8b864f438f06c56fae')],
         'tv-evangelizar.br': [('https://www.open-epg.com/files/brazil.xml.gz',
                                'TVEvangelizar.br')]},
 'rakuten': {'canal-like-mais': [('https://raw.githubusercontent.com/BuddyChewChew/lg-playlist-generator/main/LG_Channels_EPG_output/LG_Channels_BR.xml',
                                  'cnlli6000000009')],
             'dum-dum': [('https://raw.githubusercontent.com/limaalef/BrazilTVEPG/main/claro.xml',
                          'DumDum')],
             'euronews-portugues': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/mpt-epg.xml.gz',
                                     'EuronewsPortuguese.fr')],
             'hunter-x-hunter': [('https://i.mjh.nz/PlutoTV/br.xml.gz',
                                  '65d9167818036500080e8780')],
             'inspetor-bugiganga': [('https://i.mjh.nz/PlutoTV/br.xml.gz',
                                     '69162648d03565d6c8c8df97')],
             'inu-yasha': [('https://i.mjh.nz/PlutoTV/br.xml.gz', '66b26681d2d50d00083abe8b')],
             'os-smurfs': [('https://i.mjh.nz/PlutoTV/br.xml.gz', '68b88ae1943f6fb1fb2ad749')],
             'record-news': [('https://raw.githubusercontent.com/limaalef/BrazilTVEPG/main/claro.xml',
                              'RECORD NEWS')],
             'trace-brazuca': [('https://www.open-epg.com/files/brazil.xml.gz', 'TraceBrazuca.br')],
             'trace-latina': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/mpt-epg.xml.gz',
                               'TraceLatina.fr')],
             'trace-urban': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/mpt-epg.xml.gz',
                              'TraceUrban.fr')],
             'tv-evangelizar': [('https://raw.githubusercontent.com/limaalef/BrazilTVEPG/main/vivoplay.xml',
                                 'TV Evangelizar')],
             'x-sports': [('https://raw.githubusercontent.com/limaalef/BrazilTVEPG/main/xsports.xml',
                           'X Sports')]},
 'samsung': {'fifa-plus-brasil': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/rk-epg.xml.gz',
                                   'fifa-plus-pt-new')],
             'netmovies': [('https://i.mjh.nz/PlutoTV/br.xml.gz', '663b9de4f999220008230fa8')],
             'red-bull-tv-brasil': [('https://i.mjh.nz/PlutoTV/br.xml.gz',
                                     '67813f3162bf016db944c9ab')],
             'smbr-amor-de-aluguel-by-noverama': [('https://i.mjh.nz/PlutoTV/br.xml.gz',
                                                   '6a565d9022790c74de2e98f6')],
             'smbr-bandnews-fm': [('https://www.open-epg.com/files/brazil.xml', 'BandNews.br')],
             'smbr-boruto-next-generation': [('https://i.mjh.nz/PlutoTV/br.xml.gz',
                                              '656f389c3944b60008e5bdab')],
             'smbr-canal-l-ke': [('https://raw.githubusercontent.com/limaalef/BrazilTVEPG/main/claro.xml',
                                  'LIKE')],
             'smbr-canal-uol': [('https://i.mjh.nz/PlutoTV/br.xml.gz', '64b9370b409629000802d32b')],
             'smbr-caras-tv': [('https://www.open-epg.com/files/brazil.xml', 'CarasTV.br')],
             'smbr-cindie-lite-portuguese': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/lugo-epg.xml.gz',
                                              'cindie-tv-br')],
             'smbr-d-p-a-fast': [('https://www.open-epg.com/files/brazil.xml', 'DPAFast.br')],
             'smbr-fifa-plus': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/rk-epg.xml.gz',
                                 'fifa-plus-pt-new')],
             'smbr-grjingo-filmes-de-faroeste': [('https://i.mjh.nz/SamsungTVPlus/all.xml.gz',
                                                  'GBBD500007TG')],
             'smbr-jovem-pan-news': [('https://raw.githubusercontent.com/riverpso/epg/main/epg.xml.gz',
                                      'Jovem.Pan.News.br')],
             'smbr-love-nature': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/mpt-epg.xml.gz',
                                   'LoveNature.ca')],
             'smbr-luxe-fireplace-vibes': [('https://i.mjh.nz/SamsungTVPlus/all.xml.gz',
                                            'CA29000043R')],
             'smbr-malhacao-fast': [('https://www.open-epg.com/files/brazil.xml',
                                     'MalhacaoFast.br')],
             'smbr-mark-rober-tv': [('https://i.mjh.nz/SamsungTVPlus/all.xml.gz', 'IN3900022KR')],
             'smbr-mr-bean-animated': [('https://i.mjh.nz/PlutoTV/br.xml.gz',
                                        '69fca7dd2387729708faa32c')],
             'smbr-mr-bean-live-action': [('https://i.mjh.nz/SamsungTVPlus/all.xml.gz',
                                           'GB4000008O5')],
             'smbr-mytime-movie-network': [('https://raw.githubusercontent.com/riverpso/epg/main/epg.xml.gz',
                                            'MyTimeMovieNetwork.br')],
             'smbr-nbc-news-now': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/mpt-epg.xml.gz',
                                    'NBCNewsNOW.us')],
             'smbr-negocio-fechado': [('https://i.mjh.nz/PlutoTV/br.xml.gz',
                                       '64ad7394798def00087b2bfe')],
             'smbr-nick-junior-club': [('https://i.mjh.nz/PlutoTV/br.xml.gz',
                                        '6824ce95f09106f4b18f4114')],
             'smbr-oeste-tv': [('https://www.open-epg.com/files/brazil.xml', 'TVOeste.br')],
             'smbr-pluto-tv-masterchef': [('https://i.mjh.nz/PlutoTV/br.xml.gz',
                                           '6077045b6031bd00078de127')],
             'smbr-pluto-tv-moraguinhos': [('https://i.mjh.nz/PlutoTV/br.xml.gz',
                                            '63eba189c111bc0008ff59c5')],
             'smbr-pokemon': [('https://i.mjh.nz/PlutoTV/br.xml.gz', '687007a8ee4155e89a8f6d67')],
             'smbr-royalworld-nobreza-e-dinastias': [('https://i.mjh.nz/SamsungTVPlus/all.xml.gz',
                                                      'ESBD1400003QN')],
             'smbr-salon-line': [('https://i.mjh.nz/PlutoTV/br.xml.gz',
                                  '66a7d0e0cd0d310008448610')],
             'smbr-sonic': [('https://i.mjh.nz/SamsungTVPlus/all.xml.gz', 'GB370000369')],
             'smbr-spark-tv': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/ro-epg.xml.gz',
                                'eb1dbd690001553eacdf32d7b155b933')],
             'smbr-stingray-classica': [('https://i.mjh.nz/SamsungTVPlus/all.xml.gz',
                                         'USBD350002623')],
             'smbr-toon-goggles': [('https://i.mjh.nz/SamsungTVPlus/all.xml.gz', 'USBB1900004J9')],
             'smbr-top-barca': [('https://i.mjh.nz/PlutoTV/br.xml.gz', '6888ee858f4a4aa11feb9430')],
             'smbr-topa-ou-nao-topa-eua': [('https://i.mjh.nz/PlutoTV/br.xml.gz',
                                            '69fca82395df3283d2b60ef9')],
             'smbr-tvt-news': [('https://iptv-epg.org/files/epg-br.xml.gz', 'tvt.br')],
             'smbr-ufc': [('https://i.mjh.nz/PlutoTV/br.xml.gz', '69a20556814d27f4ae630a92')],
             'smbr-veja-mais': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/lugo-epg.xml.gz',
                                 'veja-br')],
             'smbr-vida-real': [('https://raw.githubusercontent.com/riverpso/listas-portugal/main/lugo-epg.xml.gz',
                                 'filmelier-tv-vida-real-br')],
             'smbr-western-bound-em-portuges': [('https://i.mjh.nz/SamsungTVPlus/all.xml.gz',
                                                 'CABC2300007YT')],
             'smbr-woohoo-surf': [('https://www.open-epg.com/files/brazil.xml', 'WooHooSurf.br')],
             'smbr-world-poker-tour-em-portuguese': [('https://i.mjh.nz/PlutoTV/br.xml.gz',
                                                      '63eba66da8b2270008436b10')],
             'smbr-world-poker-tour-portuguese': [('https://i.mjh.nz/PlutoTV/br.xml.gz',
                                                   '63eba66da8b2270008436b10')],
             'smbr-xsports': [('https://raw.githubusercontent.com/limaalef/BrazilTVEPG/main/xsports.xml',
                               'X Sports')]},
 'soul': {'soul-149': [('https://awtv.nuvemplay.live/epg/guia.xml', 'awtv')]}}

GENERICO = {
    "program", "programme", "programa", "live", "ao vivo",
    "sem titulo", "untitled", "to be announced", "tba",
    "music", "musica", "no information", "sem informacao",
    "programacao", "programming",
}

_cache = {}


def _norm(texto):
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", texto.lower()).strip()


def parse_dt(valor):
    """Data XMLTV com fuso para datetime consciente, ou None."""
    m = re.match(
        r"^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})"
        r"\s*([+-]\d{4})?$", (valor or "").strip())
    if not m:
        return None
    ano, mes, dia, hora, minuto, segundo = (int(x) for x in m.groups()[:6])
    fuso = m.group(7) or "+0000"
    sinal = 1 if fuso[0] == "+" else -1
    desloc = timedelta(hours=int(fuso[1:3]), minutes=int(fuso[3:5])) * sinal
    try:
        return datetime(ano, mes, dia, hora, minuto, segundo,
                        tzinfo=timezone(desloc))
    except ValueError:
        return None


def _ler_fonte(url, ids=None):
    """Le XMLTV guardando so os canais pedidos, em fluxo."""
    chave = (url, frozenset(ids) if ids else None)
    if chave in _cache:
        return _cache[chave]
    dados = None
    ultimo_erro = None
    for tentativa in range(3):
        try:
            req = urllib.request.Request(url, headers=UA)
            with _urlopen_espacado(req, timeout=180) as resposta:
                dados = resposta.read()
            break
        except Exception as erro:
            ultimo_erro = erro
            import time
            time.sleep(3 * (tentativa + 1))
    if dados is None:
        raise ultimo_erro
    if dados[:2] == b"\x1f\x8b":
        dados = gzip.decompress(dados)
    elif dados[:6] == b"\xfd7zXZ\x00":
        dados = lzma.decompress(dados)
    por_canal = {}
    import io
    for _evento, elemento in ET.iterparse(io.BytesIO(dados),
                                          events=("end",)):
        if elemento.tag == "programme":
            canal = elemento.get("channel") or ""
            if ids is None or canal in ids:
                por_canal.setdefault(canal, []).append(
                    copy.deepcopy(elemento))
            elemento.clear()
        elif elemento.tag == "channel":
            elemento.clear()
    _cache[chave] = por_canal
    return por_canal


def _reais(programas, nome_canal="", agora=None):
    """So programas reais nao terminados, horas validas."""
    agora = agora or datetime.now(timezone.utc)
    limite = agora - timedelta(hours=12)
    nome_norm = _norm(nome_canal)
    saida = []
    for programa in programas:
        inicio = parse_dt(programa.get("start"))
        fim = parse_dt(programa.get("stop"))
        if not inicio or not fim or fim <= inicio or fim <= limite:
            continue
        titulo = (programa.findtext("title") or "").strip()
        if not titulo or _norm(titulo) in GENERICO:
            continue
        subtitulo = (programa.findtext("sub-title") or "").strip()
        if nome_norm and _norm(titulo) == nome_norm and not subtitulo:
            continue
        if (fim - inicio).total_seconds() < 120:
            continue
        saida.append(programa)
    return saida


def resolver_sobreposicoes(programas):
    """Duplicados exactos fora, zero sobreposicoes por canal.

    Ordena por inicio e, no mesmo inicio, fica o mais longo e
    com mais texto. Programa que comeca antes do fim do aceite
    anterior sai, excepto mesmo titulo encostado ou sobreposto,
    que alarga o aceite ate ao fim mais tarde.
    """
    por_canal = {}
    for programa in programas:
        por_canal.setdefault(programa.get("channel") or "",
                             []).append(programa)
    saida = []
    removidos = 0
    for canal, lista in por_canal.items():
        vistos = set()
        unicos = []
        for programa in lista:
            chave = (programa.get("start"), programa.get("stop"),
                     (programa.findtext("title") or "").strip())
            if chave in vistos:
                removidos += 1
                continue
            vistos.add(chave)
            unicos.append(programa)

        def ordem(p):
            inicio = parse_dt(p.get("start"))
            fim = parse_dt(p.get("stop"))
            texto = sum(len((e.text or "")) for e in p.iter())
            return (inicio or datetime.max.replace(tzinfo=timezone.utc),
                    -(fim - inicio).total_seconds() if inicio and fim else 0,
                    -texto)

        aceites = []
        for programa in sorted(unicos, key=ordem):
            inicio = parse_dt(programa.get("start"))
            fim = parse_dt(programa.get("stop"))
            if not inicio or not fim or fim <= inicio:
                removidos += 1
                continue
            if aceites:
                ultimo = aceites[-1]
                ultimo_fim = parse_dt(ultimo.get("stop"))
                if inicio < ultimo_fim:
                    mesmo = (_norm(programa.findtext("title"))
                             == _norm(ultimo.findtext("title")))
                    if mesmo and fim > ultimo_fim:
                        ultimo.set("stop", programa.get("stop"))
                    removidos += 1
                    continue
            aceites.append(programa)
        saida.extend(aceites)
    return saida, removidos


def programas_extra(servico, ids_sem_programas, nomes=None,
                    traduzir=None, traduzir_resumos=False):
    """Programas extra por identificador da lista.

    So para canais sem programas no guia proprio. Devolve
    (dict id -> [elementos programme], estado por canal).
    Falha de fonte deixa o canal sem programas, sem inventar.
    """
    nomes = nomes or {}
    tabela = CORRESPONDENCIAS.get(servico, {})
    _ids_por_url = {}
    for _cid in ids_sem_programas:
        for _url, _id_fonte in tabela.get(_cid, []):
            _ids_por_url.setdefault(_url, set()).add(_id_fonte)
    resultado = {}
    estado = {}
    for canal_id in ids_sem_programas:
        fontes = tabela.get(canal_id)
        if not fontes:
            continue
        for url, id_fonte in fontes:
            try:
                candidatos = _ler_fonte(url, _ids_por_url.get(url)).get(id_fonte, [])
            except Exception as erro:
                estado[canal_id] = {
                    "fonte": url, "id_fonte": id_fonte,
                    "erro": f"{type(erro).__name__}: {erro}"[:200]}
                print(f"epg extra {servico} {canal_id} sem leitura: "
                      f"{erro}", file=sys.stderr)
                continue
            reais = _reais(candidatos, nomes.get(canal_id, ""))
            if not reais:
                continue
            copias = []
            for programa in reais:
                copia = copy.deepcopy(programa)
                copia.set("channel", canal_id)
                for icone in copia.findall("icon"):
                    copia.remove(icone)
                if traduzir and traduzir_resumos:
                    for tag, sub in (("desc", False),
                                     ("sub-title", True)):
                        for elemento in copia.findall(tag):
                            if elemento.text:
                                elemento.text = traduzir(
                                    elemento.text, subtitulo=sub)
                copias.append(copia)
            copias, removidos = resolver_sobreposicoes(copias)
            if not copias:
                continue
            resultado[canal_id] = copias
            estado[canal_id] = {
                "fonte": url, "id_fonte": id_fonte,
                "programas": len(copias),
                "sobreposicoes_removidas": removidos}
            break
    return resultado, estado
