import axios from 'axios'

const client = axios.create({
  baseURL: import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000',
  timeout: 300_000,
})

function unwrapError(error) {
  const detail = error?.response?.data?.detail
  return new Error(typeof detail === 'string' ? detail : error.message || 'Невідома помилка')
}

async function call(promise) {
  try {
    const { data } = await promise
    return data
  } catch (error) {
    throw unwrapError(error)
  }
}

export const api = {
  baseURL: client.defaults.baseURL,

  uploadSpec({ specText, specUrl, postmanText, markdownText, markdownName, project, useLlm }) {
    const documents = markdownText ? [{ name: markdownName || 'docs.md', text: markdownText }] : []
    return call(
      client.post('/api/specs', {
        spec_text: specText || null,
        spec_url: specUrl || null,
        postman_text: postmanText || null,
        documents,
        project: project || 'default',
        use_llm_extraction: useLlm,
      }),
    )
  },

  generateTests(specId, mode = 'hybrid') {
    return call(client.post(`/api/specs/${specId}/generate-tests`, null, { params: { mode } }))
  },

  runTests(specId, { baseUrl, defaultHeaders }) {
    return call(
      client.post(`/api/specs/${specId}/run`, {
        base_url: baseUrl,
        default_headers: defaultHeaders || {},
      }),
    )
  },

  diff(specId) {
    return call(client.get(`/api/specs/${specId}/diff`))
  },

  regenerate(specId, mode = 'hybrid') {
    return call(client.post(`/api/specs/${specId}/regenerate`, null, { params: { mode } }))
  },

  runs(specId) {
    return call(client.get(`/api/specs/${specId}/runs`))
  },

  exportUrl(specId, kind) {
    return kind === 'pytest'
      ? `${client.defaults.baseURL}/api/specs/${specId}/export/pytest`
      : `${client.defaults.baseURL}/api/specs/${specId}/runs/latest/${kind}`
  },
}
