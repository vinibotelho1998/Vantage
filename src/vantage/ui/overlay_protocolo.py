"""Conversa entre o app e o processo que mostra o overlay por cima do jogo.

No Wayland uma janela comum fica ATRAS de um jogo em tela cheia: o KWin poe a janela
em tela cheia ativa numa camada acima de qualquer "manter acima". So' uma superficie
de layer-shell (camada de overlay) fica por cima, e o Qt nao deixa misturar essa
superficie com as janelas comuns do mesmo processo. Entao o painel continua sendo
desenhado pelo app, fora da tela, e um processo pequeno so' o exibe.

O fluxo e' de mao unica, pela entrada padrao do auxiliar: mensagens de cabecalho fixo
(magia, tipo, tamanho) seguidas do conteudo. Se o app morre, a entrada fecha e o
auxiliar sai sozinho.
"""
from __future__ import annotations

import json
import struct

MAGIA = b"VOV1"
QUADRO, POSICAO, ESCONDER = 1, 2, 3
_CABECALHO = struct.Struct("<4sB3xI")
_QUADRO = struct.Struct("<IId")
LIMITE = 64 * 1024 * 1024
"""Teto de uma mensagem: um quadro de 4K tem ~33 MB."""


def empacotar(tipo: int, conteudo: bytes = b"") -> bytes:
    return _CABECALHO.pack(MAGIA, tipo, len(conteudo)) + conteudo


def quadro(largura: int, altura: int, escala: float, pixels: bytes) -> bytes:
    """Imagem ARGB32 com alfa premultiplicado, linhas coladas (largura * 4 bytes)."""
    if len(pixels) != largura * altura * 4:
        raise ValueError("tamanho dos pixels nao bate com largura x altura")
    return empacotar(QUADRO, _QUADRO.pack(largura, altura, float(escala)) + pixels)


def ler_quadro(conteudo: bytes) -> tuple[int, int, float, memoryview]:
    largura, altura, escala = _QUADRO.unpack_from(conteudo, 0)
    pixels = memoryview(conteudo)[_QUADRO.size:]
    if largura <= 0 or altura <= 0 or escala <= 0 or len(pixels) != largura * altura * 4:
        raise ValueError("quadro invalido")
    return largura, altura, escala, pixels


def posicao(tela: str, canto: str, margem: int, largura: int, altura: int) -> bytes:
    """Onde o painel fica: tela (nome do monitor), canto ("top-left"...), margem e tamanho logicos."""
    corpo = {"tela": tela, "canto": canto, "margem": int(margem), "largura": int(largura),
             "altura": int(altura)}
    return empacotar(POSICAO, json.dumps(corpo).encode("utf-8"))


def ler_posicao(conteudo: bytes) -> dict:
    dados = json.loads(bytes(conteudo).decode("utf-8"))
    return {
        "tela": str(dados.get("tela", "")),
        "canto": str(dados.get("canto", "top-left")),
        "margem": max(0, int(dados.get("margem", 0))),
        "largura": max(1, int(dados.get("largura", 1))),
        "altura": max(1, int(dados.get("altura", 1))),
    }


class Leitor:
    """Junta bytes soltos e entrega mensagens inteiras (tipo, conteudo)."""

    def __init__(self) -> None:
        self._resto = bytearray()

    def alimentar(self, dados: bytes) -> list[tuple[int, bytes]]:
        self._resto += dados
        saida: list[tuple[int, bytes]] = []
        while len(self._resto) >= _CABECALHO.size:
            magia, tipo, tamanho = _CABECALHO.unpack_from(self._resto, 0)
            if magia != MAGIA or tamanho > LIMITE:
                self._resto.clear()
                raise ValueError("fluxo de mensagens corrompido")
            fim = _CABECALHO.size + tamanho
            if len(self._resto) < fim:
                break
            saida.append((tipo, bytes(self._resto[_CABECALHO.size:fim])))
            del self._resto[:fim]
        return saida


def ancoras(canto: str) -> int:
    """Bordas do layer-shell para o canto: 1 topo, 2 base, 4 esquerda, 8 direita."""
    vertical, _, horizontal = canto.partition("-")
    return (2 if vertical == "bottom" else 1) | (8 if horizontal == "right" else 4)
