"""A combinacao e calibrada em total diario, mas o detector de enchente usa
3/6/12/24 h. Aqui: total do dia da combinacao (mapa de quantis, validacao mes a
mes) distribuido nas horas de tres jeitos, comparado com o maior acumulado de
3/6/12/24 h de cada dia. Mesma regra do servidor (gerar_calibracao.combinar):
medido so de estacao-dia valida, previsto na media dos 8 pontos, forma do
ECMWF so com todas as horas do dia e total corrigido <= razao * total ECMWF."""
import numpy as np, pandas as pd
import avaliar as a, carregar as c


def dia_brt(idx):
    return (idx - pd.Timedelta(hours=3)).normalize()


def max_janela(h, n):
    loc = h.copy(); loc.index = loc.index - pd.Timedelta(hours=3)
    return loc.rolling(n).sum().resample("D").max()


med_h = c.medido()
valido = a.medido_dia().notna()                  # estacao-dia aceita no diario
ok_h = valido.reindex(dia_brt(med_h.index)).set_axis(med_h.index).fillna(False)
obs_h = med_h.where(ok_h).mean(axis=1)
obs_d, P = a.carregar_tudo()
for L in (1, 2):
    o, F = a.no_lead(obs_d, P, L)
    H = pd.DataFrame({m: c.previsto(m, L).reindex(med_h.index).mean(axis=1) for m in F.columns})
    meanH = H.mean(axis=1)
    meses = o.index.to_period("M")
    fator = []
    for mes in meses.unique():
        te, tr = meses == mes, meses != mes
        m_tr, m_te = F[tr].mean(axis=1), F[te].mean(axis=1)
        fator.append((a.mapa_quantis(m_tr, o[tr], m_te) / m_te.replace(0, np.nan)).fillna(0))
    fator = pd.concat(fator)
    dias = dia_brt(meanH.index)
    comb = pd.Series(meanH.to_numpy() * fator.reindex(dias).to_numpy(), index=meanH.index)
    ec = H["ecmwf_ifs"]
    soma = lambda s: s.groupby(dias).transform("sum").to_numpy()
    conta = lambda s: s.notna().groupby(dias).transform("sum").to_numpy()
    comb_tot = soma(comb)

    def forma(s, razao=np.inf):
        t = soma(s)
        usa = (t > 0) & (comb_tot <= razao * t) & (conta(s) == conta(meanH))
        return pd.Series(np.where(usa, s.to_numpy() / np.where(t > 0, t, 1) * comb_tot,
                                  comb.to_numpy()), index=s.index)

    variantes = {"ECMWF": ec, "media": comb, "forma ECMWF": forma(ec),
                 "forma ECMWF r<=2": forma(ec, 2), "forma ECMWF r<=4": forma(ec, 4)}
    for k, v in variantes.items():
        print(f"L{L} {k}: maior hora prevista {v.max():.1f} mm, horas >= 10 mm: {(v >= 10).sum()}")
    print(f"L{L} medido: maior hora {obs_h.max():.1f} mm, horas >= 10 mm: {(obs_h >= 10).sum()}")
    for n in (3, 6, 12, 24):
        mo = max_janela(obs_h, n).reindex(o.index)
        mx = {k: max_janela(s, n).reindex(o.index) for k, s in variantes.items()}
        ok = mo.notna() & pd.concat(mx, axis=1).notna().all(axis=1)
        forte = (mo >= {3: 15, 6: 20, 12: 30, 24: 40}[n]) & ok
        txt = " | ".join(f"{k}: erro {abs(v[ok]-mo[ok]).mean():.2f} forte {v[forte].mean():.1f}"
                         for k, v in mx.items())
        print(f"L{L} {n:2d}h (fortes {forte.sum()}, medido {mo[forte].mean():.1f}) {txt}")
