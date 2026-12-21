"""Baixa do Open-Meteo (Previous Runs API) a chuva prevista por cada modelo,
com 0 a 7 dias de antecedencia, no ponto de cada pluviometro da rede.
Uso: python3 baixar_modelos.py   (cache em dados/modelos/, nao rebaixa)"""
import time, urllib.request, pathlib
from carregar import arquivo_modelo

ESTACOES = {  # so as que medem chuva (config.js REG)
    "EXFP-RK01": (-29.500, -50.405), "EXFP-AR01": (-29.490, -50.570),
    "EXRL-IN01": (-29.550, -50.570), "EXRZ-CH01": (-29.575, -50.420),
    "EXRL-MG01": (-29.590, -50.530), "EXRL-BV01": (-29.640, -50.460),
    "EXFP-CP01": (-29.660, -50.625), "RSRL-RB02": (-29.650, -50.545),
}
MODELOS = ["ecmwf_ifs", "ecmwf_ifs025", "ecmwf_aifs025_single", "gfs_global",
           "icon_global", "gem_global", "jma_gsm", "ukmo_global_deterministic_10km",
           "meteofrance_arpege_world", "cma_grapes_global"]
VARS = ["precipitation"] + [f"precipitation_previous_day{d}" for d in range(1, 8)]
INICIO, FIM = "2025-12-01", "2026-12-19"
DEST = pathlib.Path(__file__).parent / "dados" / "modelos"


def baixar(code, lat, lon, modelo):
    arq = arquivo_modelo(code, modelo)
    if arq.exists():
        return
    url = ("https://previous-runs-api.open-meteo.com/v1/forecast"
           f"?latitude={lat}&longitude={lon}&hourly={','.join(VARS)}"
           f"&models={modelo}&start_date={INICIO}&end_date={FIM}&timezone=GMT")
    for tent in range(4):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                arq.write_bytes(r.read())
            return
        except Exception as e:  # limite por minuto: espera e tenta de novo
            print("  erro", code, modelo, e)
            time.sleep(30 * (tent + 1))
    raise SystemExit(f"falhou {code} {modelo}")


if __name__ == "__main__":
    DEST.mkdir(parents=True, exist_ok=True)
    for code, (lat, lon) in ESTACOES.items():
        for m in MODELOS:
            baixar(code, lat, lon, m)
            print(code, m)
            time.sleep(2)
