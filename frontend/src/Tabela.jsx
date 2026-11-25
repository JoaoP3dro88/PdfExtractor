import { useDeferredValue, useEffect, useMemo, useState } from 'react'

const OBS = {
  linha_nao_lida: 'Linha não lida pelo OCR: valores em branco.',
  desvio_recalculado: 'Desvio recalculado (medido − nominal): a leitura original não batia.',
  medido_recalculado: 'Medido recalculado (nominal + desvio): a leitura original não batia.',
  sinal_corrigido: 'Sinal do valor corrigido (provável “-” espúrio do OCR).',
  valor_ausente: 'Algum valor não foi lido.',
  grupo_indefinido: 'Grupo não identificado: a lista de referência ficou incompleta por folhas com erro.',
}
const fmt = (v) => (v == null ? '' : v.toFixed(4).replace('.', ','))
const PASSO = 300

export default function Tabela({ linhas, grupos, arquivos }) {
  const [busca, setBusca] = useState('')
  const [grupo, setGrupo] = useState('')
  const [peca, setPeca] = useState('')
  const [arquivo, setArquivo] = useState('')
  const [soAtencao, setSoAtencao] = useState(false)
  const [limite, setLimite] = useState(PASSO)
  const q = useDeferredValue(busca)

  const pecas = useMemo(() => [...new Set(linhas.map((l) => l.peca))].sort((a, b) => a - b), [linhas])
  const letras = useMemo(() => [...new Set(linhas.map((l) => l.grupo))].sort(), [linhas])

  const filtradas = useMemo(() => {
    const tokens = q.trim().toUpperCase().replace(/_/g, ' ').split(/\s+/).filter(Boolean)
    return linhas.filter((l) =>
      (!grupo || l.grupo === grupo) &&
      (!peca || l.peca === Number(peca)) &&
      (!arquivo || l.arquivo === arquivo) &&
      (!soAtencao || l.obs) &&
      tokens.every((t) => l._busca.includes(t)))
  }, [linhas, q, grupo, peca, arquivo, soAtencao])

  useEffect(() => setLimite(PASSO), [q, grupo, peca, arquivo, soAtencao])

  const comAtencao = filtradas.reduce((n, l) => n + (l.obs ? 1 : 0), 0)
  const multi = arquivos.length > 1

  return (
    <section className="cartao">
      <h2>Dados extraídos</h2>
      <div className="filtros">
        <input
          type="search" className="busca" value={busca} placeholder="Buscar descrição (ex.: 41B SUP)…"
          onChange={(e) => setBusca(e.target.value)}
        />
        {multi && (
          <select value={arquivo} onChange={(e) => setArquivo(e.target.value)}>
            <option value="">Todos os arquivos</option>
            {arquivos.map((a) => <option key={a}>{a}</option>)}
          </select>
        )}
        <select value={grupo} onChange={(e) => setGrupo(e.target.value)}>
          <option value="">Todos os grupos</option>
          {letras.map((g) => <option key={g} value={g}>{g} · {grupos[g] || ''}</option>)}
        </select>
        <select value={peca} onChange={(e) => setPeca(e.target.value)}>
          <option value="">Todas as peças</option>
          {pecas.map((p) => <option key={p} value={p}>Peça {p}</option>)}
        </select>
        <label className="opcao">
          <input type="checkbox" checked={soAtencao} onChange={(e) => setSoAtencao(e.target.checked)} />
          Só com atenção
        </label>
      </div>

      <p className="dica">
        {filtradas.length} linhas
        {comAtencao > 0 && <> · <span className="alerta pequeno">!</span> {comAtencao} para conferir</>}
      </p>

      <div className="rolagem">
        <table className="dados">
          <thead>
            <tr>
              <th></th>
              {multi && <th>Arquivo</th>}
              <th>Peça</th><th>Grupo</th><th>Descrição</th>
              <th className="num">Medido</th><th className="num">Nominal</th>
              <th className="num">Desvio</th><th className="num">Tol+</th><th className="num">Tol-</th>
            </tr>
          </thead>
          <tbody>
            {filtradas.slice(0, limite).map((l) => (
              <tr key={l._k} className={l.obs ? 'atencao' : ''}>
                <td>
                  {l.obs && (
                    <span
                      className="alerta" role="img" aria-label="Conferir esta linha"
                      title={l.obs.split(';').map((o) => OBS[o] || o).join('\n')}
                    >!</span>
                  )}
                </td>
                {multi && <td>{l.arquivo}</td>}
                <td>{l.peca}</td><td>{l.grupo}</td><td className="desc">{l.descricao}</td>
                <td className="num">{fmt(l.medido)}</td><td className="num">{fmt(l.nominal)}</td>
                <td className="num">{fmt(l.desvio)}</td><td className="num">{fmt(l.tol_mais)}</td>
                <td className="num">{fmt(l.tol_menos)}</td>
              </tr>
            ))}
            {filtradas.length === 0 && (
              <tr><td colSpan={multi ? 10 : 9} className="vazio">Nenhuma linha encontrada.</td></tr>
            )}
          </tbody>
        </table>
      </div>
      {filtradas.length > limite && (
        <button onClick={() => setLimite((n) => n + PASSO)}>
          Mostrar mais ({filtradas.length - limite} restantes)
        </button>
      )}
    </section>
  )
}