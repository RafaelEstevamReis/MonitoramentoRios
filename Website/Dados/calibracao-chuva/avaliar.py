"""Confronta chuva prevista x medida na bacia e testa formas de melhorar.

Unidade de comparacao: dia local (BRT, UTC-3), chuva media da bacia = media
dos pluviometros validos naquele dia (>= MIN_EST). O modelo e lido nos MESMOS
pontos e com a MESMA mascara, para nao comparar coisas diferentes.

Uso: .venv/bin/python avaliar.py  -> imprime tabelas e grava resultados/*.csv
"""
import pathlib
import numpy as np
import pandas as pd
import carregar as c

MODELOS = ["ecmwf_ifs", "ecmwf_ifs025", "ecmwf_aifs025_single", "gfs_global",
           "icon_global", "gem_global", "jma_gsm", "ukmo_global_deterministic_10km",
           "meteofrance_arpege_world", "cma_grapes_global"]
CURTO = {"ecmwf_ifs": "ECMWF 9km", "ecmwf_ifs025": "ECMWF 25km",
         "ecmwf_aifs025_single": "ECMWF IA", "gfs_global": "GFS (EUA)",
         "icon_global": "ICON (Alemanha)", "gem_global": "GEM (Canadá)",
         "jma_gsm": "JMA (Japão)", "ukmo_global_deterministic_10km": "UKMO (Reino Unido)",
         "meteofrance_arpege_world": "ARPEGE (França)", "cma_grapes_global": "CMA (China)"}
LEADS = range(0, 8)
MIN_EST = 4          # pluviometros validos para o dia contar
COB_DIA = 0.8        # fracao de horas validas para o dia da estacao contar
TRAVADO_MM = 0.5     # estacao <= isso com a mediana das outras >= VIZ_MM: sensor travado
VIZ_MM = 10.0
LIMIARES = [1, 10, 25, 40]
OUT = pathlib.Path(__file__).parent / "resultados"


# ---------- dados diarios ----------------------------------------------------
def para_dia(h: pd.DataFrame, cob_min: float = COB_DIA) -> pd.DataFrame:
    """Soma por dia BRT exigindo cobertura; dia incompleto vira NaN.
    Indice de h = inicio da hora (UTC). Cobertura sobre 24 h: borda nao conta."""
    loc = h.copy()
    loc.index = loc.index - pd.Timedelta(hours=3)
    soma = loc.resample("D").sum(min_count=1)
    cob = loc.notna().resample("D").sum() / 24
    return soma.where(cob >= cob_min)


def medido_dia() -> pd.DataFrame:
    d = para_dia(c.medido())
    # sensor travado: zero enquanto a vizinhanca leva chuva forte (IN01 em jul/26)
    for col in d.columns:
        viz = d.drop(columns=col).median(axis=1)
        d.loc[(d[col] <= TRAVADO_MM) & (viz >= VIZ_MM), col] = np.nan
    return d


def carregar_tudo():
    """Medido: media dos pluviometros validos no dia. Previsto: media dos 8
    pontos sempre (o servidor nao sabe na emissao qual estacao vai falhar)."""
    obs_e = medido_dia()
    ok = obs_e.notna()
    dias = ok.sum(axis=1) >= MIN_EST
    obs = obs_e.where(ok).mean(axis=1)[dias]
    prev = {}
    for m in MODELOS:
        for L in LEADS:
            pd_ = para_dia(c.previsto(m, L), cob_min=1.0).reindex(index=obs_e.index)
            prev[(m, L)] = pd_.mean(axis=1, skipna=False)[dias]
    P = pd.DataFrame(prev).dropna(axis=1, how="all")  # modelo sem aquele lead
    P.columns = pd.MultiIndex.from_tuples(P.columns, names=["modelo", "lead"])
    return obs, P


def no_lead(obs, P, L):
    """Mesmos dias para todos os modelos daquele lead (comparacao justa)."""
    F = P.xs(L, level="lead", axis=1)
    junto = F.notna().all(axis=1)
    return obs[junto], F[junto]


# ---------- metricas ----------------------------------------------------------
def tabela_contingencia(o, f, lim):
    a = ((f >= lim) & (o >= lim)).sum()   # acerto
    b = ((f >= lim) & (o < lim)).sum()    # alarme falso
    cc = ((f < lim) & (o >= lim)).sum()   # surpresa
    d = ((f < lim) & (o < lim)).sum()
    return a, b, cc, d


def metricas(o: pd.Series, f: pd.Series) -> dict:
    r = {"dias": len(o), "MAE": (f - o).abs().mean(),
         "vies%": 100 * (f.sum() / o.sum() - 1),
         "corr": np.corrcoef(o, f)[0, 1]}
    a, b, cc, d = tabela_contingencia(o, f, 1)
    r["acerto_chove%"] = 100 * (a + d) / len(o)
    for lim in LIMIARES:
        a, b, cc, d = tabela_contingencia(o, f, lim)
        r[f"POD{lim}"] = 100 * a / (a + cc) if a + cc else np.nan     # pegou
        r[f"FAR{lim}"] = 100 * b / (a + b) if a + b else np.nan       # alarme falso
        r[f"CSI{lim}"] = 100 * a / (a + b + cc) if a + b + cc else np.nan
    return r


def janela(s, n: int):
    """Soma de n dias CONSECUTIVOS de calendario (dia faltando -> janela NaN).
    Cada dia vem da rodada de L dias antes dele: e retrospectiva de rodadas
    distintas, nao uma previsao de n dias emitida de uma vez."""
    return s.asfreq("D").rolling(n, min_periods=n).sum()


def acumulado(s: pd.Series, n: int) -> pd.Series:
    return janela(s, n).iloc[n - 1::n].dropna()  # janelas que nao se sobrepoem


# ---------- combinacoes (validacao cruzada mes a mes) --------------------------
def fator_vies(o, f):
    return o.sum() / f.sum() if f.sum() > 0 else 1.0


def mapa_quantis(f_treino, o_treino, f_alvo):
    """Troca o valor previsto pelo valor medido de mesmo quantil (no treino)."""
    qs = np.linspace(0, 1, 101)
    fq, oq = np.quantile(f_treino, qs), np.quantile(o_treino, qs)
    fq, idx = np.unique(fq, return_index=True)
    return pd.Series(np.interp(f_alvo, fq, oq[idx], right=None), index=f_alvo.index) \
        + np.maximum(f_alvo - fq[-1], 0) * (oq[-1] / fq[-1] if fq[-1] > 0 else 1)


MIN_TREINO_PASSADO = 90


def candidatos(obs, F, so_passado=False):
    """Devolve {nome: serie prevista fora da amostra} para um lead.
    so_passado: treina so com meses anteriores (como seria na operacao)."""
    meses = obs.index.to_period("M")
    saida = {k: [] for k in ["media todos", "mediana todos", "media top3",
                             "pesos 1/MAE", "media todos corr. vies",
                             "top3 corr. vies", "media todos quantis",
                             "quantis da media"]}
    for mes in meses.unique():
        te, tr = meses == mes, meses != mes
        if so_passado:
            tr = meses < mes
            if tr.sum() < MIN_TREINO_PASSADO:
                continue
        o_tr, F_tr, F_te = obs[tr], F[tr], F[te]
        mae = (F_tr.sub(o_tr, axis=0)).abs().mean().sort_values()
        top3 = list(mae.index[:3])
        fat = {m: fator_vies(o_tr, F_tr[m]) for m in F.columns}
        Fc = F_te.mul(pd.Series(fat))
        Fq = pd.DataFrame({m: mapa_quantis(F_tr[m], o_tr, F_te[m]) for m in F.columns})
        w = 1 / mae
        saida["media todos"].append(F_te.mean(axis=1))
        saida["mediana todos"].append(F_te.median(axis=1))
        saida["media top3"].append(F_te[top3].mean(axis=1))
        saida["pesos 1/MAE"].append((F_te * w).sum(axis=1) / w.sum())
        saida["media todos corr. vies"].append(Fc.mean(axis=1))
        saida["top3 corr. vies"].append(Fc[top3].mean(axis=1))
        saida["media todos quantis"].append(Fq.mean(axis=1))
        # media primeiro, depois corrige a distribuicao: nao achata o extremo
        saida["quantis da media"].append(mapa_quantis(F_tr.mean(axis=1), o_tr, F_te.mean(axis=1)))
    return {k: pd.concat(v).sort_index() for k, v in saida.items()}


def ic_diferenca_mae(o, f_novo, f_atual, n=2000, bloco=7, seed=1):
    """Intervalo de 90% da reducao de MAE (mm/dia), reamostrando semanas de
    calendario inteiras (chuva de um dia puxa a do outro, dia a dia seria
    otimista). Dia sem dado fica NaN dentro da semana."""
    rng = np.random.default_rng(seed)
    d = ((f_atual - o).abs() - (f_novo - o).abs()).asfreq("D").to_numpy()
    nb = len(d) // bloco
    blocos = d[: nb * bloco].reshape(nb, bloco)
    amostras = [np.nanmean(blocos[rng.integers(0, nb, nb)]) for _ in range(n)]
    return np.percentile(amostras, [5, 95])


def votacao(o, F, lim):
    """Alarme quando >= k modelos preveem >= lim mm. Linha por k."""
    votos = (F >= lim).sum(axis=1)
    linhas = []
    for k in range(1, F.shape[1] + 1):
        a, b, cc, _ = tabela_contingencia(o, votos.where(votos >= k, 0).clip(upper=1) * lim, lim)
        if a + b == 0:
            break
        linhas.append({"k modelos": k, "eventos": a + cc, "pegou": a, "perdeu": cc,
                       "alarme falso": b})
    return pd.DataFrame(linhas)


# ---------- relatorio ----------------------------------------------------------
def main():
    OUT.mkdir(exist_ok=True)
    obs, P = carregar_tudo()
    print(f"dias comparados: {len(obs)}  ({obs.index.min().date()} a {obs.index.max().date()})"
          f"  chuva media da bacia: {obs.sum():.0f} mm")
    print("dias com chuva >=1 / >=10 / >=25 / >=40 mm:",
          [(obs >= x).sum() for x in LIMIARES],
          f"| 'sempre seco' acertaria {100 * (obs < 1).mean():.1f}% dos dias")

    linhas = []
    for L in sorted(set(P.columns.get_level_values("lead"))):
        o, F = no_lead(obs, P, L)
        for m in F.columns:
            linhas.append({"modelo": CURTO[m], "lead": L, **metricas(o, F[m])})
    T = pd.DataFrame(linhas)
    T.to_csv(OUT / "modelos_por_lead.csv", index=False)
    cols = ["modelo", "MAE", "vies%", "corr", "acerto_chove%", "POD10", "FAR10",
            "POD25", "FAR25", "CSI25", "POD40", "CSI40"]
    for L in [1, 2, 3, 5]:
        print(f"\n== antecedencia {L} dia(s) ==")
        print(T[T.lead == L][cols].sort_values("MAE").round(1).to_string(index=False))

    print("\n== MAE (mm/dia) por antecedencia ==")
    print(T.pivot(index="modelo", columns="lead", values="MAE").round(2).to_string())
    print("\n== CSI25 por antecedencia ==")
    print(T.pivot(index="modelo", columns="lead", values="CSI25").round(0).to_string())

    # acumulados de 3 dias (o que importa para enchente)
    lin3 = []
    for L in (1, 2):
        o, F = no_lead(obs, P, L)
        for m in F.columns:
            o3, f3 = acumulado(o, 3), acumulado(F[m], 3)
            lin3.append({"modelo": CURTO[m], "lead": L, "MAE3d": (f3 - o3).abs().mean(),
                         **{k: v for k, v in metricas(o3, f3).items() if k in ("vies%", "corr")}})
    print("\n== acumulado de 3 dias ==")
    print(pd.DataFrame(lin3).sort_values(["lead", "MAE3d"]).round(1).to_string(index=False))

    # combinacoes fora da amostra
    linc = []
    for L in [1, 2, 3, 5]:
        o, F = no_lead(obs, P, L)
        for nome, f in candidatos(o, F).items():
            linc.append({"lead": L, "metodo": nome, **metricas(o.loc[f.index], f)})
        linc.append({"lead": L, "metodo": "ATUAL ECMWF 9km", **metricas(o, F["ecmwf_ifs"])})
        cand = candidatos(o, F)
        for nome in ("media todos quantis", "quantis da media", "mediana todos"):
            lo, hi = ic_diferenca_mae(o, cand[nome], F["ecmwf_ifs"])
            print(f"lead {L}: {nome} reduz o MAE do atual entre {lo:.2f} e {hi:.2f} mm/dia (90%)")
        # como seria na operacao: tabela feita so com os meses anteriores
        f = candidatos(o, F, so_passado=True)["quantis da media"]
        ok, at = o.loc[f.index], F["ecmwf_ifs"].loc[f.index]
        lo, hi = ic_diferenca_mae(ok, f, at)
        print(f"lead {L}: quantis da media SO PASSADO ({len(f)} dias, desde {f.index.min().date()}): "
              f"MAE {(f - ok).abs().mean():.2f} x atual {(at - ok).abs().mean():.2f}; "
              f"reducao entre {lo:.2f} e {hi:.2f} mm/dia (90%)")
    C = pd.DataFrame(linc)
    C.to_csv(OUT / "combinacoes.csv", index=False)
    print("\n== combinacoes (validacao mes a mes, fora da amostra) ==")
    for L in [1, 2, 3, 5]:
        print(f"-- antecedencia {L} --")
        print(C[C.lead == L][["metodo", "MAE", "vies%", "corr", "acerto_chove%",
                               "POD25", "FAR25", "CSI25", "CSI40"]]
              .sort_values("MAE").round(1).to_string(index=False))

    # maiores dias de chuva: o que cada modelo previu 1 dia antes
    o, F = no_lead(obs, P, 1)
    top = o.sort_values(ascending=False).head(12).index.sort_values()
    G = pd.DataFrame({"medido": o[top]})
    for m in F.columns:
        G[CURTO[m]] = F[m][top]
    print("\n== 12 dias mais chuvosos (media da bacia) x previsto 1 dia antes ==")
    print(G.round(0).to_string())

    # alarme por votacao: dia >= 25 mm e 3 dias >= 50 mm
    for L in (1, 2):
        o, F = no_lead(obs, P, L)
        print(f"\n== votacao, antecedencia {L}: dia >= 25 mm ==")
        print(votacao(o, F, 25).to_string(index=False))
        atual = tabela_contingencia(o, F["ecmwf_ifs"], 25)
        print(f"   atual ECMWF 9km: pegou {atual[0]}, perdeu {atual[2]}, alarme falso {atual[1]}")
        o3 = janela(o, 3).dropna()
        F3 = F.asfreq("D").rolling(3, min_periods=3).sum().loc[o3.index]
        print(f"== votacao, antecedencia {L}: 3 dias seguidos >= 50 mm (janela movel) ==")
        print(votacao(o3, F3, 50).to_string(index=False))
        atual = tabela_contingencia(o3, F3["ecmwf_ifs"], 50)
        print(f"   atual ECMWF 9km: pegou {atual[0]}, perdeu {atual[2]}, alarme falso {atual[1]}")


if __name__ == "__main__":
    main()
