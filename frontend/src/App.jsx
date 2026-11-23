import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  apagarJob, dadosJob, enviarPdf, listarArquivos, statusJob, urlArquivo, urlLote, urlZip,
} from './api'
import Tabela from './Tabela.jsx'

const CHAVE = 'extrator:jobs'
const FINAIS = new Set(['concluido', 'erro'])
const lerIds = () => {
  try { const v = JSON.parse(localStorage.getItem(CHAVE) || '[]'); return Array.isArray(v) ? v : [] } catch { return [] }
}
const fmtTamanho = (b) => (b >= 1048576 ? `${(b / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1024))} KB`)

function CartaoJob({ id, st, onApagar }) {
  const [lista, setLista] = useState(null)
  const abrir = async (e) => {
    if (e.target.open && !lista) {
      try { setLista(await listarArquivos(id)) } catch { setLista([]) }
    }
  }
  const estado = st?.estado
  return (
    <div className="job">
      <div className="job-topo">
        <strong>{st?.nome_original || '…'}</strong>
        {FINAIS.has(estado) && <button className="mini" onClick={() => onApagar(id)}>Remover</button>}
      </div>

      {!st && <span className="dica">Carregando…</span>}
      {estado === 'na_fila' && (
        <span className="dica">Na fila{st.posicao_na_fila ? ` (posição ${st.posicao_na_fila})` : ''}…</span>
      )}
      {estado === 'processando' && (
        <>
          <span className="dica">Lendo folhas: {st.folhas_prontas} de {st.total_folhas} ({st.progresso}%)</span>
          <div className="barra"><div style={{ width: `${st.progresso}%` }} /></div>
        </>
      )}
      {estado === 'erro' && <div className="aviso erro">Falhou: {st.erro}</div>}
      {estado === 'concluido' && (
        <>
          {st.resumo && (
            <span className="dica">
              {st.resumo.pecas} peças · {st.resumo.caracteristicas} características ·{' '}
              {st.resumo.linhas_revisar} para revisar
            </span>
          )}
          {st.resumo?.avisos?.map((a, i) => <div key={i} className="aviso">{a}</div>)}
          <details onToggle={abrir}>
            <summary>Baixar CSVs deste PDF</summary>
            <a className="botao" href={urlZip(id)}>ZIP com todos</a>
            <table className="arqs">
              <tbody>
                {(lista || []).map((f) => (
                  <tr key={f.nome}>
                    <td>{f.nome}</td>
                    <td className="num">{fmtTamanho(f.bytes)}</td>
                    <td><a href={urlArquivo(id, f.nome)}>Baixar</a></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </details>
        </>
      )}
    </div>
  )
}

export default function App() {
  const [ids, setIds] = useState(lerIds)
  const [status, setStatus] = useState({})
  const [dados, setDados] = useState({})
  const [escolhidos, setEscolhidos] = useState([])
  const [padraoUs, setPadraoUs] = useState(false)
  const [upload, setUpload] = useState(null)       // null | {atual, total, pct}
  const [erros, setErros] = useState([])
  const [arrastando, setArrastando] = useState(false)
  const inputRef = useRef(null)
  const statusRef = useRef({})
  const pedidos = useRef(new Set())

  useEffect(() => {
    try { localStorage.setItem(CHAVE, JSON.stringify(ids)) } catch { /* ok */ }
  }, [ids])

  const remover = useCallback((lista) => {
    setIds((p) => p.filter((i) => !lista.includes(i)))
    lista.forEach((i) => { delete statusRef.current[i]; pedidos.current.delete(i) })
    setStatus({ ...statusRef.current })
    setDados((p) => { const n = { ...p }; lista.forEach((i) => delete n[i]); return n })
  }, [])

  // Polling a cada 3 s enquanto houver job não finalizado
  useEffect(() => {
    if (!ids.length) return
    let ativo = true
    let timer
    const aberto = () => ids.some((i) => !FINAIS.has(statusRef.current[i]?.estado))
    const tick = async () => {
      const pendentes = ids.filter((i) => !FINAIS.has(statusRef.current[i]?.estado))
      await Promise.all(pendentes.map(async (id) => {
        try {
          const st = await statusJob(id)
          if (!ativo) return
          statusRef.current[id] = st
        } catch (e) {
          if (!ativo) return
          if (e.status === 404) remover([id])         // expirou ou foi apagado
          else setErros([e.message])
        }
      }))
      if (!ativo) return
      setStatus({ ...statusRef.current })
      if (aberto()) timer = setTimeout(tick, 3000)
    }
    tick()
    return () => { ativo = false; clearTimeout(timer) }
  }, [ids, remover])

  // Carrega os dados de cada job concluído (uma vez)
  useEffect(() => {
    for (const id of ids) {
      if (status[id]?.estado === 'concluido' && !pedidos.current.has(id)) {
        pedidos.current.add(id)
        dadosJob(id)
          .then((d) => setDados((p) => ({ ...p, [id]: d })))
          .catch((e) => setDados((p) => ({ ...p, [id]: { erro: e.message, linhas: [], grupos: {} } })))
      }
    }
  }, [status, ids])

  // Rótulos únicos por arquivo + linhas de todos os jobs
  const { linhas, grupos, arquivos } = useMemo(() => {
    const stems = ids.map((i) => (status[i]?.nome_original || i).replace(/\.pdf$/i, ''))
    const todas = []
    const gr = {}
    const nomes = []
    ids.forEach((id, k) => {
      const d = dados[id]
      if (!d?.linhas) return
      const rotulo = stems.filter((s) => s === stems[k]).length > 1 ? `${stems[k]} (${id.slice(0, 6)})` : stems[k]
      nomes.push(rotulo)
      Object.assign(gr, d.grupos)
      d.linhas.forEach((l, n) => todas.push({
        ...l, arquivo: rotulo, _k: `${id}-${n}`,
        _busca: l.descricao.toUpperCase().replace(/_/g, ' '),
      }))
    })
    return { linhas: todas, grupos: gr, arquivos: nomes }
  }, [ids, status, dados])

  const concluidos = ids.filter((i) => status[i]?.estado === 'concluido')
  const errosDados = ids.map((i) => dados[i]?.erro).filter(Boolean)

  const escolher = (fs) => {
    const pdfs = [...fs].filter((f) => /\.pdf$/i.test(f.name))
    if (pdfs.length < fs.length) setErros(['Alguns arquivos foram ignorados: só PDF é aceito.'])
    else setErros([])
    setEscolhidos((p) => [...p, ...pdfs.filter((f) => !p.some((x) => x.name === f.name && x.size === f.size))])
  }

  const enviar = async () => {
    const falhas = []
    const lote = escolhidos
    for (let i = 0; i < lote.length; i++) {
      setUpload({ atual: i + 1, total: lote.length, pct: 0 })
      try {
        const r = await enviarPdf(lote[i], padraoUs, (pct) => setUpload({ atual: i + 1, total: lote.length, pct }))
        setIds((p) => [...p, r.id])
      } catch (e) {
        falhas.push(`${lote[i].name}: ${e.message}`)
      }
    }
    setUpload(null); setEscolhidos([]); setErros(falhas)
  }

  const apagarUm = async (id) => {
    try { await apagarJob(id) } catch { /* só limpa da tela */ }
    remover([id])
  }
  const limparTudo = async () => {
    const finais = ids.filter((i) => FINAIS.has(status[i]?.estado))
    await Promise.all(finais.map((i) => apagarJob(i).catch(() => null)))
    remover(finais)
  }

  return (
    <main className="app">
      <header>
        <h1>Extrator de Relatórios</h1>
        <p>Envie um ou mais PDFs escaneados, confira os dados e baixe os CSVs.</p>
      </header>

      {[...erros, ...errosDados].map((e, i) => <div key={i} className="aviso erro" role="alert">{e}</div>)}

      <section className="cartao">
        <div
          className={`drop ${arrastando ? 'ativo' : ''}`}
          onClick={() => inputRef.current?.click()}
          onDragOver={(e) => { e.preventDefault(); setArrastando(true) }}
          onDragLeave={() => setArrastando(false)}
          onDrop={(e) => { e.preventDefault(); setArrastando(false); escolher(e.dataTransfer.files) }}
        >
          <input
            ref={inputRef} type="file" accept="application/pdf,.pdf" multiple hidden
            onChange={(e) => { escolher(e.target.files); e.target.value = '' }}
          />
          <strong>Arraste os PDFs aqui</strong>
          <span>ou clique para escolher (pode selecionar vários)</span>
        </div>

        {escolhidos.length > 0 && (
          <ul className="escolhidos">
            {escolhidos.map((f) => (
              <li key={f.name + f.size}>
                {f.name} <span className="dica">{fmtTamanho(f.size)}</span>
                {!upload && (
                  <button className="mini" onClick={() => setEscolhidos((p) => p.filter((x) => x !== f))}>✕</button>
                )}
              </li>
            ))}
          </ul>
        )}

        <label className="opcao">
          <input type="checkbox" checked={padraoUs} onChange={(e) => setPadraoUs(e.target.checked)} />
          Padrão US nos CSVs (separador «,» e decimal «.»). Desmarcado: «;» e «,» para Excel BR.
        </label>

        {upload && (
          <>
            <span className="dica">Enviando arquivo {upload.atual} de {upload.total}… {upload.pct}%</span>
            <div className="barra"><div style={{ width: `${upload.pct}%` }} /></div>
          </>
        )}

        <button className="primario" disabled={!escolhidos.length || !!upload} onClick={enviar}>
          {upload ? 'Enviando…' : `Extrair${escolhidos.length > 1 ? ` (${escolhidos.length} PDFs)` : ''}`}
        </button>
      </section>

      {ids.length > 0 && (
        <section className="cartao">
          <div className="job-topo">
            <h2>Arquivos</h2>
            <div className="acoes">
              {concluidos.length > 1 && (
                <a className="botao primario" href={urlLote(concluidos)}>Baixar agregado (ZIP)</a>
              )}
              <button className="mini" onClick={limparTudo}>Remover concluídos</button>
            </div>
          </div>
          {ids.map((id) => <CartaoJob key={id} id={id} st={status[id]} onApagar={apagarUm} />)}
        </section>
      )}

      {linhas.length > 0 && <Tabela linhas={linhas} grupos={grupos} arquivos={arquivos} />}
    </main>
  )
}