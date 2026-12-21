"""Gera a tabela de correcao da chuva prevista usada pelo servidor.

Saida: ../Web.Data/Services/calibracao-chuva.json (recurso embutido no Web.Data).

Para refazer a calibracao (a cada 1 ou 2 trimestres):
  1. ajustar INICIO/FIM em baixar_modelos.py e rodar (cache em dados/modelos/)
  2. baixar o medido das estacoes (ver carregar.py) para dados/estacoes/<id>.json:
     GET /estacoes/lastHourly?lastHours=8990&estacao=<id>
  3. python avaliar.py        -> confere se a combinacao ainda ganha do ECMWF
  4. python gerar_calibracao.py

Como o servidor usa a tabela (ver combinar() abaixo, referencia da versao C#):
  - media da chuva de cada modelo nos pontos das estacoes, hora a hora
    (valor negativo do modelo vira 0);
  - media dos modelos daquele prazo (lead = dias a frente, dia de Brasilia).
    O valor do Open-Meteo em T e a chuva de T-1h a T: o dia e o de T-1h,
    igual ao treino (a chuva das 23h-24h BRT fica no proprio dia);
  - total do dia corrigido pelo mapa de quantis do prazo (x previsto -> y medido);
  - o total corrigido e distribuido nas horas no formato do ECMWF 9 km, que
    preserva o pico curto (a media dos modelos achata o pico de 3 h). Se o
    total corrigido passa de FORMA_RAZAO_MAX vezes o do ECMWF (ECMWF quase
    seco num dia que os outros molham), a forma vem da media dos modelos:
    sem isso 0,2 mm do ECMWF viravam 5 mm concentrados numa hora so.
    No ano medido o limite 4 nao mexe no erro (picos.py), so corta o artefato.
"""
import json, pathlib
import numpy as np
import pandas as pd
import avaliar as a
import carregar as c
from baixar_modelos import ESTACOES

SAIDA = pathlib.Path(__file__).parent.parent / "Web.Data" / "Services" / "calibracao-chuva.json"
FORMA = "ecmwf_ifs"
FORMA_RAZAO_MAX = 4
QS = np.linspace(0, 1, 101)


def mapa(f, o):
    """Pares (x previsto, y medido) de mesmo quantil, x estritamente crescente."""
    fq, oq = np.quantile(f, QS), np.quantile(o, QS)
    fq, idx = np.unique(fq, return_index=True)
    return fq, oq[idx]


def aplica_mapa(x, X, Y):
    if x >= X[-1]:
        return Y[-1] + (x - X[-1]) * (Y[-1] / X[-1] if X[-1] > 0 else 1)
    return float(np.interp(x, X, Y))


def combinar(times, por_modelo, tabela, hoje_brt):
    """Referencia do algoritmo do servidor.
    times: lista de datetime UTC horarios; por_modelo: {modelo: [[mm|None]*n por ponto]}.
    Devolve lista de mm (ou None quando nao ha modelo nenhum naquela hora)."""
    n = len(times)
    media_pts = {}
    for m, pontos in por_modelo.items():
        col = []
        for i in range(n):
            v = [max(p[i], 0.0) for p in pontos if p[i] is not None]
            col.append(sum(v) / len(v) if v else None)
        media_pts[m] = col
    leads = {L["lead"]: L for L in tabela["leads"]}
    dia = [(t - pd.Timedelta(hours=4)).date() for t in times]  # T-1h, em BRT
    saida = [None] * n
    for d in sorted(set(dia)):
        idx = [i for i in range(n) if dia[i] == d]
        L = leads[min(max((d - hoje_brt).days, 0), max(leads))]
        M = {}
        for i in idx:
            v = [media_pts[m][i] for m in L["modelos"] if media_pts.get(m) and media_pts[m][i] is not None]
            if v:
                M[i] = sum(v) / len(v)
        if not M:
            continue
        tot = sum(M.values())
        x = tot * 24 / len(M)
        fator = aplica_mapa(x, L["x"], L["y"]) / x if x > 0 else 0.0
        alvo = tot * fator
        E = {i: media_pts[FORMA][i] for i in M if media_pts.get(FORMA) and media_pts[FORMA][i] is not None}
        etot = sum(E.values())
        for i in M:
            if etot > 0 and len(E) == len(M) and alvo <= tabela["forma_razao_max"] * etot:
                saida[i] = E[i] / etot * alvo
            else:
                saida[i] = M[i] * fator
    return saida


def main():
    obs, P = a.carregar_tudo()
    leads = []
    for L in sorted(set(P.columns.get_level_values("lead"))):
        o, F = a.no_lead(obs, P, L)
        X, Y = mapa(F.mean(axis=1), o)
        leads.append({"lead": int(L), "modelos": list(F.columns), "dias": int(len(o)),
                      "x": [round(float(v), 3) for v in X], "y": [round(float(v), 3) for v in Y]})
    tabela = {
        "treino": {"inicio": str(obs.index.min().date()), "fim": str(obs.index.max().date()),
                   "dias": int(len(obs))},
        "forma": FORMA,
        "forma_razao_max": FORMA_RAZAO_MAX,
        "pontos": [{"estacao": k, "lat": v[0], "lon": v[1]} for k, v in ESTACOES.items()],
        "leads": leads,
    }
    SAIDA.write_text(json.dumps(tabela, ensure_ascii=False, indent=1) + "\n")
    print("gravado", SAIDA, "| leads", [(L["lead"], len(L["modelos"]), len(L["x"])) for L in leads])


if __name__ == "__main__":
    main()
