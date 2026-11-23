export const API_BASE = (import.meta.env.VITE_API_BASE_URL ?? '').replace(/\/$/, '')
export const apiUrl = (path) => `${API_BASE}${path}`

const ERRO_REDE =
  'Não foi possível falar com o servidor. Se for o primeiro acesso neste navegador, ' +
  'abra o endereço da API uma vez e aceite o certificado.'

async function pedir(path, opcoes) {
  let res
  try {
    res = await fetch(apiUrl(path), opcoes)
  } catch {
    throw new Error(ERRO_REDE)
  }
  if (!res.ok) {
    let msg = `Erro ${res.status}`
    try {
      const corpo = await res.json()
      if (typeof corpo.detail === 'string') msg = corpo.detail
    } catch { /* corpo sem JSON */ }
    const e = new Error(msg)
    e.status = res.status
    throw e
  }
  return res.json()
}

export const statusJob = (id) => pedir(`/api/jobs/${id}`)
export const listarArquivos = (id) => pedir(`/api/jobs/${id}/arquivos`)
export const dadosJob = (id) => pedir(`/api/jobs/${id}/dados`)
export const urlLote = (ids) => apiUrl(`/api/lote/download?ids=${ids.join(',')}`)
export const apagarJob = (id) => pedir(`/api/jobs/${id}`, { method: 'DELETE' })

export const urlArquivo = (id, nome) => apiUrl(`/api/jobs/${id}/arquivos/${encodeURIComponent(nome)}`)
export const urlZip = (id) => apiUrl(`/api/jobs/${id}/download`)

/** Envia o PDF com progresso de upload (fetch não expõe esse progresso). */
export function enviarPdf(arquivo, padraoUs, onProgresso) {
  return new Promise((resolve, reject) => {
    const form = new FormData()
    form.append('file', arquivo)
    form.append('padrao_us', padraoUs ? 'true' : 'false')

    const xhr = new XMLHttpRequest()
    xhr.open('POST', apiUrl('/api/jobs'))
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgresso(Math.round((e.loaded * 100) / e.total))
    }
    xhr.onerror = () => reject(new Error(ERRO_REDE))
    xhr.onload = () => {
      let corpo = {}
      try { corpo = JSON.parse(xhr.responseText) } catch { /* sem JSON */ }
      if (xhr.status >= 200 && xhr.status < 300) return resolve(corpo)
      reject(new Error(typeof corpo.detail === 'string' ? corpo.detail : `Erro ${xhr.status}`))
    }
    xhr.send(form)
  })
}