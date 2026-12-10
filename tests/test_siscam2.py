"""Versão nova do SISCAM contra páginas reais salvas de camaracordeiropolis.sp.gov.br/siscam."""
import json
import re
from datetime import date

from conftest import FIX
from configurar import eh_siscam, eh_siscam2
from fontes.siscam2 import (Siscam2, eh_resposta, ids_da_lista, ler_data_documento, ler_lista, ler_vereadores,
                            nome_parlamentar, para_propositura, total_da_lista)

RAIZ = "https://www.camaracordeiropolis.sp.gov.br"
BASE = RAIZ + "/siscam"
RX = re.compile(r"prefeit|executivo")


def pagina(nome):
    return (FIX / "siscam2" / nome).read_text("utf-8")


def test_detecta_versao_nova_e_nao_confunde_com_a_antiga():
    assert eh_siscam2(pagina("home.html"))
    assert not eh_siscam2((FIX / "siscam" / "home.html").read_text("utf-8"))
    assert eh_siscam(pagina("home.html"))   # por isso detectar() testa a versão nova primeiro


def test_lista_de_indicacoes():
    html = pagina("lista_indicacoes.html")
    itens = ler_lista(html)
    assert len(itens) == 15 and total_da_lista(html) == 957
    assert ids_da_lista(html) == [i["id"] for i in itens]
    p = para_propositura(itens[0], "Indicações", BASE, RX)
    assert (p["id"], p["titulo"], p["numero"], p["ano"], p["data"]) == (88507, "Indicação Nº 957/2025", 957, 2025, "2025-12-22")
    assert p["familia"] == "indicacao" and p["situacao"] == "Encaminhado (a)"
    assert p["autoria"] == ["Vilson Natal Caleffi (Caleffi)"] and not p["executivo"]
    assert p["assunto"] == "Manutenção geral em toda a extensão da calçada da Escola Jamil."
    assert p["url"] == f"{BASE}/Documentos/Details?id=88507"
    assert itens[0]["relacionados"] == [(92141, "Resposta Nº 1/2026")]


def test_autoria_com_varios_vereadores():
    itens = {i["titulo"]: i for i in ler_lista(pagina("lista_requerimentos.html"))}
    p = para_propositura(itens["Requerimento Nº 22/2025"], "Requerimentos", BASE, RX)
    assert p["autoria"] == ["Deize Cristina Bettin Carron (Deize Bettin)", "Sidnei Gâmbaro (Sidnei)",
                            "Vilson Natal Caleffi (Caleffi)"]


def test_vetos():
    v = ler_lista(pagina("lista_vetos.html"))[0]
    assert v["titulo"] == "Veto Nº 1/2025" and v["campos"]["Situação"] == "Aprovado(a)"
    assert v["relacionados"] == [(84841, "Projeto de Lei Nº 41/2025")]


def test_vereadores_do_site_da_camara():
    vs = ler_vereadores(pagina("vereadores.html"), RAIZ)
    assert len(vs) == 9
    assert vs[0] == {"id": 2047, "nome": "Paulo Cesar Morais de Oliveira", "partido": "União Brasil",
                     "foto": f"{RAIZ}/Vereadores?id=51&handler=ImagemVereadores",
                     "perfil": f"{RAIZ}/Vereadores/Details?id=2047"}


def test_nome_parlamentar_e_resposta():
    assert nome_parlamentar("Paulo Cesar Morais de Oliveira (Paulo da Educação)") == "Paulo da Educação"
    assert nome_parlamentar("Ailton Barbosa") == "Ailton Barbosa"
    assert eh_resposta("Resposta Nº 1/2026") and not eh_resposta("Parecer Nº 3/2025")
    assert ler_data_documento(pagina("resposta.html")) == "2026-03-27"


class ClienteFalso:
    """Responde com as fixtures conforme o endereço pedido."""
    pedidos = 0

    def html(self, url, params=None):
        if "TipoId=39" in url:
            return pagina("lista_requerimentos.html")
        if "AutorId=" in url or "TipoId=" in url:
            return "<html></html>"
        if url.endswith("/Vereadores"):
            return pagina("vereadores.html")
        if "Details?id=" in url:
            return pagina("resposta.html")
        raise AssertionError(url)

    def json(self, url, params=None):
        assert params["handler"] == "autor"
        return json.loads(pagina("autores.json"))


def test_adaptador_completo_com_cliente_falso():
    cfg = {"url_base": BASE, "codigos_tipos": {"39": "Requerimentos"}, "siscam2": {"grupo": 3}, "mesclar_autores": {}}
    f = Siscam2(cfg, ClienteFalso())
    props = f.proposituras(date(2025, 1, 1), date(2025, 12, 31))
    assert len(props) == 38 and all(p["familia"] == "requerimento" for p in props)
    resp = f.respostas(date(2025, 1, 1), date(2025, 12, 31))
    assert {r["doc"] for r in resp} >= {85255, 85254} and all(r["data"] == "2026-03-27" for r in resp)
    vs = f.vereadores(date(2025, 1, 1), date(2028, 12, 31), ativos=[2047, 999])
    assert vs[0]["nome"] == "Paulo da Educação" and vs[0]["situacao"] == "titular"
    assert vs[-1]["id"] == 999 and vs[-1]["situacao"] == "fora"
    assert f.vetos(date(2025, 1, 1), date(2025, 12, 31)) is None   # sem tipo_veto no cfg
