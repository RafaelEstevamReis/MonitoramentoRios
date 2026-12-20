namespace Web.Data.Services;

using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;

// Chuva prevista combinada de 10 modelos, com a correcao calibrada nas estacoes.
// Algoritmo de referencia: Website/Dados/calibracao-chuva/gerar_calibracao.py (combinar).
public static class ChuvaCombinada
{
    private const string RecursoTabela = "Web.Data.Services.calibracao-chuva.json";

    // Carregada uma vez, sob demanda; o Lazy evita tocar no recurso em testes que passam a tabela.
    public static readonly Lazy<TabelaChuva> Tabela = new(CarregaTabela);

    private static TabelaChuva CarregaTabela()
    {
        using var stream = typeof(ChuvaCombinada).Assembly.GetManifestResourceStream(RecursoTabela)
            ?? throw new InvalidOperationException($"Recurso {RecursoTabela} nao encontrado");
        using var reader = new StreamReader(stream);
        return JsonConvert.DeserializeObject<TabelaChuva>(reader.ReadToEnd())
            ?? throw new InvalidOperationException("Tabela de calibracao vazia");
    }

    public static double?[] Combinar(
        IReadOnlyList<DateTime> times,
        IReadOnlyDictionary<string, double?[][]> porModelo,
        TabelaChuva tabela,
        DateTime hojeBrt)
    {
        int n = times.Count;
        var mediaPts = new Dictionary<string, double?[]>();
        foreach (var (modelo, pontos) in porModelo)
        {
            var col = new double?[n];
            for (int i = 0; i < n; i++)
            {
                double soma = 0;
                int qtd = 0;
                foreach (var ponto in pontos)
                {
                    if (ponto[i].HasValue)
                    {
                        soma += Math.Max(ponto[i]!.Value, 0);
                        qtd++;
                    }
                }
                col[i] = qtd > 0 ? soma / qtd : null;
            }
            mediaPts[modelo] = col;
        }

        var leads = new Dictionary<int, LeadChuva>();
        foreach (var lead in tabela.Leads)
            leads[lead.Lead] = lead;
        int maiorLead = leads.Keys.Max();

        var dia = new DateTime[n];
        for (int i = 0; i < n; i++)
            dia[i] = times[i].AddHours(-4).Date; // T e a chuva de T-1h a T; dia BRT comeca em T-1h BRT.

        var saida = new double?[n];
        foreach (var d in dia.Distinct().OrderBy(x => x))
        {
            var idx = new List<int>();
            for (int i = 0; i < n; i++)
                if (dia[i] == d) idx.Add(i);

            int leadDia = (int)(d - hojeBrt.Date).TotalDays;
            leadDia = Math.Min(Math.Max(leadDia, 0), maiorLead);
            var L = leads[leadDia];

            // Hora sem nenhum modelo daquele prazo fica nula e nao entra na conta do dia.
            var M = new Dictionary<int, double>();
            foreach (var i in idx)
            {
                double soma = 0;
                int qtd = 0;
                foreach (var m in L.Modelos)
                {
                    if (mediaPts.TryGetValue(m, out var col) && col[i].HasValue)
                    {
                        soma += col[i]!.Value;
                        qtd++;
                    }
                }
                if (qtd > 0)
                    M[i] = soma / qtd;
            }
            if (M.Count == 0)
                continue;

            double tot = 0;
            foreach (var v in M.Values) tot += v;
            double x = tot * 24 / M.Count;
            double fator = x > 0 ? AplicaMapa(x, L.X, L.Y) / x : 0.0;
            double alvo = tot * fator;

            // Forma das horas vem do ECMWF quando o total corrigido nao passa do limite.
            var E = new Dictionary<int, double>();
            if (mediaPts.TryGetValue(tabela.Forma, out var forma))
            {
                foreach (var i in M.Keys)
                    if (forma[i].HasValue)
                        E[i] = forma[i]!.Value;
            }
            double etot = 0;
            foreach (var v in E.Values) etot += v;

            foreach (var (i, media) in M)
            {
                if (etot > 0 && E.Count == M.Count && alvo <= tabela.FormaRazaoMax * etot)
                    saida[i] = E[i] / etot * alvo;
                else
                    saida[i] = media * fator;
            }
        }
        return saida;
    }

    public static double AplicaMapa(double x, IReadOnlyList<double> X, IReadOnlyList<double> Y)
    {
        int ult = X.Count - 1;
        if (x >= X[ult])
        {
            double inclinacao = X[ult] > 0 ? Y[ult] / X[ult] : 1;
            return Y[ult] + (x - X[ult]) * inclinacao;
        }
        if (x <= X[0])
            return Y[0];

        // Interpolacao linear no trecho X[i] <= x <= X[i+1] (mesmo comportamento do np.interp).
        int i = 0;
        while (i < ult - 1 && X[i + 1] <= x)
            i++;
        double t = (x - X[i]) / (X[i + 1] - X[i]);
        return Y[i] + t * (Y[i + 1] - Y[i]);
    }

    // Resposta do Open-Meteo com varios pontos: array de objetos, um por ponto.
    public static (List<DateTime> Tempos, Dictionary<string, double?[][]> PorModelo) LerRespostaOpenMeteo(string json)
    {
        var pontos = JArray.Parse(json);
        var tempos = new List<DateTime>();
        var porModelo = new Dictionary<string, double?[][]>();
        if (pontos.Count == 0)
            return (tempos, porModelo);

        var hourly0 = (JObject)pontos[0]["hourly"]!;
        foreach (var prop in hourly0.Properties())
        {
            if (!prop.Name.StartsWith("precipitation_", StringComparison.Ordinal))
                continue;
            string modelo = prop.Name["precipitation_".Length..];
            porModelo[modelo] = new double?[pontos.Count][];
        }

        for (int p = 0; p < pontos.Count; p++)
        {
            var hourly = (JObject)pontos[p]["hourly"]!;
            var timeArr = (JArray)hourly["time"]!;
            if (p == 0)
            {
                foreach (var t in timeArr)
                    tempos.Add(DateTime.Parse(t.Value<string>()!, CultureInfo.InvariantCulture, DateTimeStyles.None));
            }
            foreach (var (modelo, dados) in porModelo)
            {
                var arr = hourly["precipitation_" + modelo] as JArray;
                var vals = new double?[timeArr.Count];
                if (arr != null)
                {
                    for (int h = 0; h < arr.Count && h < vals.Length; h++)
                        vals[h] = arr[h].Type == JTokenType.Null ? null : arr[h].Value<double>();
                }
                dados[p] = vals;
            }
        }
        return (tempos, porModelo);
    }
}

public class TabelaChuva
{
    [JsonProperty("treino")] public TreinoChuva? Treino { get; set; }
    [JsonProperty("forma")] public string Forma { get; set; } = "";
    [JsonProperty("forma_razao_max")] public double FormaRazaoMax { get; set; }
    [JsonProperty("pontos")] public PontoChuva[] Pontos { get; set; } = [];
    [JsonProperty("leads")] public LeadChuva[] Leads { get; set; } = [];
}

public class TreinoChuva
{
    [JsonProperty("inicio")] public string Inicio { get; set; } = "";
    [JsonProperty("fim")] public string Fim { get; set; } = "";
    [JsonProperty("dias")] public int Dias { get; set; }
}

public class PontoChuva
{
    [JsonProperty("estacao")] public string Estacao { get; set; } = "";
    [JsonProperty("lat")] public double Lat { get; set; }
    [JsonProperty("lon")] public double Lon { get; set; }
}

public class LeadChuva
{
    [JsonProperty("lead")] public int Lead { get; set; }
    [JsonProperty("modelos")] public string[] Modelos { get; set; } = [];
    [JsonProperty("dias")] public int Dias { get; set; }
    [JsonProperty("x")] public double[] X { get; set; } = [];
    [JsonProperty("y")] public double[] Y { get; set; } = [];
}
