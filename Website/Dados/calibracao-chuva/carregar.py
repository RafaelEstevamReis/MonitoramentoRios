"""Carrega chuva medida (estacoes) e prevista (modelos) em tabelas horarias UTC.

Convencoes:
- Estacao: linha com dataHoraDadosUTC=H agrega as leituras da hora [H, H+1).
- Open-Meteo: precipitation em T e a soma de (T-1, T]. Por isso a hora medida H
  casa com o valor previsto em T=H+1.
- Cada estacao tem seu ritmo (terceiros mandam 5 leituras/h, RB02 manda 20):
  hora medida so vale com >= MIN_COB do ritmo usual dela; hora sem dado fica
  NaN, nunca zero.
"""
import json, pathlib
import numpy as np
import pandas as pd

BASE = pathlib.Path(__file__).parent / "dados"
IDS = {
    "EXFP-RK01": "A954066DFFE75CEB", "EXFP-AR01": "D251E57DD415F69E",
    "EXRL-IN01": "936F7F3769D0B500", "EXRZ-CH01": "D01D80E734592AFB",
    "EXRL-MG01": "CEF2144E84EF82A0", "EXRL-BV01": "91661F2504450922",
    "EXFP-CP01": "726A95A4D3247CB4", "RSRL-RB02": "5BA69743261D364A",
}
MIN_COB = 0.6
HORA_MAX_MM = 120  # acima disso em 1 h e defeito de sensor, nao chuva


def medido() -> pd.DataFrame:
    """Colunas = estacao, indice = hora UTC (inicio da hora), valor = mm."""
    cols = {}
    for code, sid in IDS.items():
        rows = [r for r in json.loads((BASE / "estacoes" / f"{sid}.json").read_text())
                if r]  # API junta a hora parcial, que pode vir null
        ritmo = pd.Series([r.get("dataCount") or 0 for r in rows]).mode()[0]
        s = {}
        for r in rows:
            p = r.get("precipitacaoTotal_Hora")
            if p is None or (r.get("dataCount") or 0) < MIN_COB * ritmo or p < 0 or p > HORA_MAX_MM:
                continue
            t = pd.Timestamp(r["dataHoraDadosUTC"].rstrip("Z"))
            s[t] = p
        cols[code] = pd.Series(s, dtype=float)
    df = pd.DataFrame(cols).sort_index()
    return df.reindex(pd.date_range(df.index.min(), df.index.max(), freq="h"))


def previsto(modelo: str, lead: int) -> pd.DataFrame:
    """lead 0 = rodada mais recente; 1..7 = previsto N dias antes.
    Indice deslocado 1 h para tras: passa a valer o inicio da hora (igual ao medido).
    Modelo as vezes devolve -0,0x mm: chuva negativa vira 0 (o servidor faz igual)."""
    var = "precipitation" if lead == 0 else f"precipitation_previous_day{lead}"
    cols = {}
    for code in IDS:
        h = json.loads(arquivo_modelo(code, modelo).read_text())["hourly"]
        idx = pd.to_datetime(h["time"]) - pd.Timedelta(hours=1)
        cols[code] = pd.Series(h[var], index=idx, dtype=float).clip(lower=0)
    return pd.DataFrame(cols)


def arquivo_modelo(code: str, modelo: str) -> pathlib.Path:
    """Cache com o periodo no nome: mudar INICIO/FIM baixa de novo."""
    from baixar_modelos import INICIO, FIM
    return BASE / "modelos" / f"{code}__{modelo}__{INICIO}_{FIM}.json"
